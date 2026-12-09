"""Núcleo del transcode-proxy — portado tal cual de app.py v0.1.

Mismas decisiones de diseño (ver docs/architecture.md): MPEG-TS por pipe,
lectura local cuando el fichero está montado, subs extraídos con caché y
nunca bloqueando el stream, selección de audio con fallbacks, NVENC con
fallback a CPU, vida de sesión ligada a la conexión.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
import uuid

from .. import config

VID, AUD, SUB = 1, 2, 3
# idioma pedido -> códigos ISO-639-2/1 a cazar en languageCode/languageTag
LANG = {"es": ("spa", "es"), "en": ("eng", "en"), "fr": ("fre", "fr"),
        "de": ("ger", "de"), "it": ("ita", "it"), "pt": ("por", "pt"),
        "ja": ("jpn", "ja"), "ca": ("cat", "ca")}
TEXT_SUBS = {"subrip", "ass", "ssa", "srt", "webvtt", "mov_text"}
# subtítulos de imagen (PGS): se cachean como .sup y se queman vía pgssub→libass
# (Plex reporta el codec como "pgs"; ffprobe, como "hdmv_pgs_subtitle")
PGS_CODECS = {"hdmv_pgs_subtitle", "pgs"}
PGS = {"enabled": False}   # lo activa vass/settings.py (ajustes globales)


def sub_codec_ok(codec: str) -> bool:
    """¿Sabemos servir esta pista de subtítulo (según ajustes globales)?"""
    return codec in TEXT_SUBS or (PGS["enabled"] and codec in PGS_CODECS)

sessions: dict[str, subprocess.Popen] = {}
# sid → clave de stream (src+item+audio+subs+fmt+maxh): un seek relanza la
# misma clave con otro start; la sesión vieja se mata al nacer la nueva sin
# esperar a que el router note la desconexión (los generators sync de
# Starlette no siempre llegan a cerrar y dejaban ffmpegs huérfanos)
session_keys: dict[str, str] = {}
sessions_lock = threading.Lock()
GPU = {"nvenc": False, "note": "sin test"}

# HDR (PQ/HLG) → SDR: sin tonemap la conversión a 8 bits deja la imagen casi
# negra en cualquier pantalla normal (los valores PQ se pintan como si fueran
# SDR). Cadena en p010 lineal: medida en una RTX 3070 Ti + x264-nvenc sobre
# 4K HEVC, da ~1.3x reescalando a 720 (a 1080 no llega al directo). Va
# DESPUÉS del scale: el pipeline float en 4K se comería el tiempo que el
# scale le ahorra al resto.
TONEMAP_VF = ["zscale=t=linear:npl=100", "tonemap=hable",
              "zscale=t=bt709:p=bt709:m=bt709:r=tv"]

sub_locks: dict = {}
# trabajos de preparación de subs (progreso para el frontend)
sub_jobs: dict[str, dict] = {}


def sub_job_key(item, want) -> str:
    return hashlib.sha1(f"{item}:{want}".encode()).hexdigest()


def register_sub_job(key: str) -> dict:
    """Trabajo en marcha para esa clave, o nuevo. Purga los terminados viejos."""
    job = sub_jobs.get(key)
    if not job or job["state"] != "running":
        if len(sub_jobs) > 200:
            for k in [k for k, v in sub_jobs.items() if v["state"] != "running"][:100]:
                del sub_jobs[k]
        job = {"state": "running", "pct": 0}
        sub_jobs[key] = job
    return job


def probe_gpu():
    """Comprueba si este contenedor puede usar NVENC (y por tanto NVDEC)."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             # 64x64 NO: está bajo el mínimo de NVENC («Frame Dimension less
             # than the minimum supported value») y el probe mentía: GPU sana
             # pasaba por GPU inexistente y todo se cocinaba en CPU a ~1x
             "-i", "color=c=black:s=320x240:d=0.1", "-c:v", "h264_nvenc",
             "-f", "null", "-"], capture_output=True, timeout=30)
        if r.returncode == 0:
            GPU.update(nvenc=True, note="h264_nvenc OK")
        else:
            GPU.update(nvenc=False, note="sin NVENC: " + r.stderr.decode()[-160:])
    except Exception as e:
        GPU.update(nvenc=False, note=f"error: {e}")


def get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def sub_ext(codec: str) -> str:
    """Extensión de caché según codec: los ASS/SSA se guardan como .ass (con
    sus estilos); convertirlos a SRT degrada el tamaño de fuente (quedan
    etiquetas <font size=..> que libass interpreta enormes)."""
    return ".ass" if codec in ("ass", "ssa") else ".srt"


def extract_sub(path, index, dest, job=None, total_s=0, mode="srt"):
    """Extrae un subtítulo embebido a SRT/ASS (lectura completa del fichero).
    mode="sup" vuelca PGS tal cual (stream copy, sin decodificar).

    Con `job` + `total_s` reporta progreso (out_time de ffmpeg / duración)
    para que el frontend pueda mostrar una barra mientras se prepara.
    """
    tmp = dest + ".tmp"
    codec_args = (["-c:s", "copy", "-f", "sup"] if mode == "sup"
                  else ["-c:s", "copy", "-f", "ass"] if mode == "ass"
                  else ["-c:s", "srt", "-f", "srt"])
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1",
           "-i", path, "-map", f"0:{index}", *codec_args, "-y", tmp]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        for line in proc.stdout:
            if job is not None and total_s and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    job["pct"] = max(0, min(99, int(us / (total_s * 1e6) * 100)))
                except ValueError:
                    pass
        proc.wait(timeout=60)
    except Exception:
        proc.kill()
        raise
    if proc.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise RuntimeError(f"fallo extrayendo subs (rc={proc.returncode})")
    if dest.endswith(".ass"):
        # el extradata ASS de los MKV suele traer un NUL que ffmpeg vuelca tal
        # cual; libass deja de parsear eventos a partir de ahí y no se ve
        # NINGÚN subtítulo (silenciosamente). Fuera.
        with open(tmp, "rb") as f:
            raw = f.read()
        if b"\x00" in raw:
            with open(tmp, "wb") as f:
                f.write(raw.replace(b"\x00", b""))
    os.replace(tmp, dest)
    if job is not None:
        job["pct"] = 100


def sub_cached(sub):
    """Fichero en caché de esa pista de texto (.srt, o .ass para ASS/SSA).

    Las PGS ya NO se cachean: el sup muxer reescribe los PTS desde las
    cabeceras internas de los segmentos en vez de copiar los del contenedor,
    y los subs quemados desde un .sup salen desincronizados ("empiezan antes
    que el metraje"). Se queman in-stream con sub_pgs_pad sobre el propio
    fichero, que es lo que hacen mpv/Plex."""
    cache = os.path.join(config.CACHE_DIR,
                         f"{sub['id']}{sub_ext(sub.get('codec') or '')}")
    return cache if (os.path.exists(cache) and os.path.getsize(cache) > 0) \
        else None


def sub_pgs_pad(streams, sub):
    """Pad de filtro para quemar una PGS in-stream: '[0:s:N]' donde N es su
    índice relativo entre las pistas de subtítulo del fichero. None si no es
    PGS (o el frontend no la pidió por id y pick_sub devolvió otra cosa)."""
    if not sub or (sub.get("codec") or "") not in PGS_CODECS:
        return None
    subs = sorted((s for s in streams if s.get("streamType") == SUB),
                  key=lambda s: s.get("index")
                  if s.get("index") is not None else 1 << 30)
    for i, s in enumerate(subs):
        if s.get("id") == sub.get("id"):
            return f"[0:s:{i}]"
    return None


def sub_cue_count(path):
    """Nº de cues de un subtítulo en caché.

    SRT: líneas '-->'. ASS: eventos 'Dialogue:'. PGS (.sup): nº de paquetes;
    sobrecontamos (cada cue son varios segmentos + EOF) pero para el umbral de
    "pista completa" da igual: una pista de créditos sigue teniendo muy pocos."""
    if path.endswith(".sup"):
        try:
            r = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "s",
                 "-count_packets", "-show_entries", "stream=nb_read_packets",
                 "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=60)
            return int((r.stdout or "0").strip() or 0)
        except Exception:
            return 0
    needle = "Dialogue:" if path.endswith(".ass") else "-->"
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return sum(1 for ln in f if needle in ln)
    except OSError:
        return 0


def extract_bg(sub, src, job=None, total_s=0):
    """Extrae subs en segundo plano: la primera reproducción irá sin ellos,
    las siguientes ya los tendrán en caché (no hacemos esperar al reproductor).
    `src` puede ser un fichero local o la URL HTTP de Plex (ffmpeg lee ambos).
    Devuelve el nº de cues extraídos (0 si falló). Las PGS no se extraen:
    se queman in-stream (ver sub_pgs_pad)."""
    if (sub.get("codec") or "") in PGS_CODECS:
        return 0
    try:
        ext = sub_ext(sub.get("codec") or "")
        cache = os.path.join(config.CACHE_DIR, f"{sub['id']}{ext}")
        lock = sub_locks.setdefault(sub["id"], threading.Lock())
        with lock:
            if not (os.path.exists(cache) and os.path.getsize(cache) > 0):
                extract_sub(src, sub["index"], cache, job, total_s,
                            mode=ext[1:])
        return sub_cue_count(cache)
    except Exception as e:
        sys.stderr.write(f"extract_bg {sub['id']} falló: {e}\n")
        if job is not None:
            job["state"] = "error"
        return 0


def extract_candidates_bg(cands, src, min_cues, job=None, total_s=0):
    """Algunos releases traen SRTs parciales (solo señales) como primera pista:
    extrae candidatas en serie hasta encontrar una que parezca completa."""
    for s in cands:
        hit = sub_cached(s)
        if hit:
            if sub_cue_count(hit) >= min_cues:
                return
            continue
        if job is not None:
            job["pct"] = 0
        if extract_bg(s, src, job, total_s) >= min_cues:
            return


def subs_prepare_bg(cands, src, min_cues, job, total_s=0):
    """Hilo de preparación: deja el job en ready/error para el polling."""
    try:
        extract_candidates_bg(cands, src, min_cues, job, total_s)
        if job["state"] == "running":
            job["state"] = "ready"
    except Exception as e:
        sys.stderr.write(f"subs_prepare falló: {e}\n")
        job["state"] = "error"


def part_from_src(src, item):
    """Part de Plex (con sus Stream) vía /library/metadata/<ratingKey>.

    /library/parts/<id> sirve el fichero, no metadatos.
    """
    m = re.search(r"/library/parts/(\d+)/", src)
    if not m:
        raise ValueError("src debe ser una URL Plex /library/parts/<id>/...")
    if not item:
        raise ValueError("falta item (ratingKey del item de Plex)")
    tok = re.search(r"[?&]X-Plex-Token=([^&]+)", src)
    from urllib.parse import urlparse
    u = urlparse(src)
    api = f"{u.scheme}://{u.netloc}/library/metadata/{item}?includeDetails=1"
    if tok:
        api += f"&X-Plex-Token={tok.group(1)}"
    mc = get_json(api).get("MediaContainer") or {}
    metas = mc.get("Metadata") or []
    if not metas:
        raise ValueError("Plex no devolvió el item")
    part_id = m.group(1)
    for media in (metas[0].get("Media") or []):
        for part in (media.get("Part") or []):
            if str(part.get("id")) == part_id:
                part["_base"] = f"{u.scheme}://{u.netloc}"
                part["_tok"] = tok.group(1) if tok else ""
                return part
    raise ValueError("el partID del src no está en el item")


def lang_ok(stream, want):
    codes = LANG.get(want, (want,))
    return (stream.get("languageCode") in codes
            or stream.get("languageTag") in codes)


def sub_forced(sub):
    """Pista forzada: por el flag del contenedor o por el título ("Forced",
    "Forzados"...). Muchas reediciones solo la marcan en el título, y las
    forzadas (cartelas) nunca deben elegirse como subtítulo normal."""
    return bool(sub.get("forced")) or bool(
        re.search(r"forc|forz", sub.get("title") or "", re.I))


def pick_audio(streams, want):
    auds = [s for s in streams if s.get("streamType") == AUD]
    if not auds:
        raise ValueError("sin pistas de audio")
    if want:
        for s in auds:
            if lang_ok(s, want):
                return s, True
    for key in ("selected", "default"):
        for s in auds:
            if s.get(key):
                return s, False
    return auds[0], False


def pick_sub(streams, want):
    if not want:
        return None
    if str(want).isdigit():
        # el frontend puede pedir la pista exacta por id de Plex (varias pistas
        # en el mismo idioma: la primera no tiene por qué ser la buena)
        return next((s for s in streams if s.get("streamType") == SUB
                     and s.get("id") == int(want)), None)
    subs = [s for s in streams if s.get("streamType") == SUB
            and sub_codec_ok(s.get("codec") or "") and lang_ok(s, want)]
    # preferir subtítulo completo: el "forzado" solo trae textos en pantalla
    subs = [s for s in subs if not sub_forced(s)] or subs
    # si ya tenemos alguna extraída, quedarse con la más poblada: entre pistas
    # del mismo idioma la primera a veces es solo de señales. Las de texto
    # pisan a las PGS aunque tengan menos cues (baratas y editables)
    best, best_n = None, -2
    for s in subs:
        p = sub_cached(s)
        n = sub_cue_count(p) if p else -1
        if p and p.endswith(".sup"):
            n -= 10 ** 9
        if n > best_n:
            best, best_n = s, n
    return best


_no_hwaccel: set[str] = set()   # sources cuyo stream NVDEC no tragó con las
                                # superficies recortadas (ver drain_stderr)


def build_cmd(src, streams, video, audio, sub_file, maxh, fmt, pgs_pad=None,
              start=0.0, fast_seek=True, hwaccel=True):
    # PGS: el filtro subtitles solo admite texto; las pistas de imagen se
    # componen in-stream (sub2video + scale2ref al tamaño de salida + overlay)
    # usando el propio fichero, con los PTS del contenedor (los de un .sup
    # extraído vienen de las cabeceras PGS y salen desincronizados)
    # `start` (segundos) habilita el seek: -ss en la ENTRADA (rápido: seek por
    # bytes en ficheros y Range en HTTP) y el stream de salida arranca en ~0
    # `fast_seek=False` lo pone DESPUÉS de -i: hay contenedores (AVI sin
    # índice por HTTP) donde el corte por bytes cae en mitad de un GOP y
    # dentro basura: el h264 que sale no tiene SPS y el aparato no lo sonda
    # («es H264 y no se puede decodificar»). Decodificar desde 0 hasta el
    # corte es lento pero limpio.
    pgs = bool(pgs_pad)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning"]
    if GPU["nvenc"] and hwaccel:
        cmd += ["-hwaccel", "cuda"]
    if start > 0 and fast_seek:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-analyzeduration", "20000000", "-probesize", "20000000",
            "-rw_timeout", "20000000", "-i", src]
    if start > 0 and not fast_seek:
        cmd += ["-ss", f"{start:.3f}"]
    scale = f"scale=-2:{maxh}" if (video.get("height") or 0) > maxh else None
    if pgs:
        ref = "[0:v]"
        fc = []
        if scale:
            fc.append(f"[0:v]{scale}[base]")
            ref = "[base]"
        fc += [f"{pgs_pad}{ref}scale2ref[pgs][m]",
               "[m][pgs]overlay=eof_action=pass,format=yuv420p[v]"]
        cmd += ["-filter_complex", ";".join(fc), "-map", "[v]"]
    else:
        cmd += ["-map", f"0:{video['index']}"]
    cmd += ["-map", f"0:{audio['index']}", "-sn", "-dn", "-map_chapters", "-1"]
    if not pgs:
        vf = []
        if scale:
            vf.append(scale)
        if video.get("hdr"):
            # -pix_fmt yuv420p abajo ya recorta los bits, pero sin tonemap el
            # PQ se pinta como SDR: en el Show/Panel la peli sale negrísima
            vf += TONEMAP_VF
        if sub_file:
            # tras -ss en la entrada los PTS salen rebasados a ~0, pero el SRT
            # conserva sus tiempos absolutos: desplazamos la línea de tiempo
            # para el filtro subtitles y la devolvemos justo después
            if start > 0:
                vf += [f"setpts=PTS+{start:.3f}/TB"]
            vf += ["format=yuv420p", f"subtitles=filename={sub_file}"]
            if start > 0:
                vf += [f"setpts=PTS-{start:.3f}/TB"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
    if GPU["nvenc"]:
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr",
                "-b:v", config.VB, "-maxrate", config.VB, "-bufsize", "6000k"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    cmd += ["-pix_fmt", "yuv420p", "-g", "50",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    if fmt == "mp4":
        cmd += ["-f", "mp4", "-movflags",
                "frag_keyframe+empty_moov+default_base_moof", "pipe:1"]
    else:
        cmd += ["-f", "mpegts", "-muxdelay", "0", "-muxpreload", "0", "pipe:1"]
    return cmd


def drain_stderr(proc, sid, key=None):
    # «NVDEC requires N decode surfaces, exceeding the hardware limit…»: el
    # stream pide más superficies de las que NVDEC da (tope del driver, no de
    # ffmpeg: extra_hw_frames no pinta aquí) y ffmpeg recorta «Decoding may
    # fail». Puede que decodifique igual (el tope es el peor caso del nivel);
    # si ADEMÁS muere, marcamos el source: la próxima sesión va sin hwaccel
    # (decode por CPU; el filtro y NVENC ya trabajan en memoria de todos modos)
    suspect = False
    for line in iter(proc.stderr.readline, b""):
        txt = line.decode(errors="replace")
        sys.stderr.write(f"[ffmpeg {sid}] {txt}")
        if key and "exceeding the hardware limit" in txt:
            suspect = True
    if suspect and proc.wait() != 0:
        if len(_no_hwaccel) > 100:
            _no_hwaccel.clear()
        _no_hwaccel.add(key)
        sys.stderr.write(f"[ffmpeg {sid}] NVDEC no digiere este stream "
                         f"(superficies recortadas y murió): sin hwaccel de aquí en adelante\n")


def start_session(src: str, item: str | None, audio_want: str, subs_want: str,
                  fmt: str, maxh: int, start: float = 0.0, stag: str = ""):
    """Prepara todo (metadatos Plex, subs, ffmpeg) antes de mandar cabeceras.

    `start` = segundos de seek: el frontend reencola la sesión ahí cuando el
    usuario arrastra la barra (un stream en vivo no se puede scrapear).

    Devuelve (proc, sid, headers). Cualquier fallo aquí se traduce en un
    JSON 502 en el router — igual que v0.1.
    """
    part = part_from_src(src, item)
    streams = part.get("Stream", [])
    video = next((s for s in streams if s.get("streamType") == VID), None)
    if video is None:
        raise ValueError("el part no tiene pista de vídeo")
    audio, audio_matched = pick_audio(streams, audio_want)
    # si el fichero está montado aquí (mismo path que ve Plex), mejor
    # lectura local que HTTP
    local = part.get("file")
    input_src = local if (local and os.path.exists(local)) else src
    sub = pick_sub(streams, subs_want)
    sub_file = None
    sub_pending = False
    pgs_pad = None
    if sub:
        by_id = str(subs_want).isdigit()
        pgs_pad = sub_pgs_pad(streams, sub)
        # "completo" ≈ un cue cada 2 min de metraje (umbral conservador)
        min_cues = max(10, int(part.get("duration") or 0) // 120000)
        sub_file = sub_cached(sub) if pgs_pad is None else None
        # una pista cacheada pero parcial (SRT de señales) no vale: mejor
        # ir sin subs y dejar que el hilo pruebe las pistas hermanas
        if sub_file and not by_id and sub_cue_count(sub_file) < min_cues:
            sub_file = None
        if pgs_pad is None and sub_file is None:
            # nunca bloquear ni tumbar el stream por los subs: extraer en
            # background (fichero montado o HTTP contra Plex) y reproducir
            # esta vez sin ellos; la próxima ya estarán en caché
            src_file = local if (local and os.path.exists(local)) else src
            if by_id:
                cands, min_cues = [sub], 0
            else:
                cands = [s for s in streams if s.get("streamType") == SUB
                         and s.get("codec") in TEXT_SUBS
                         and lang_ok(s, subs_want)
                         and not sub_forced(s)] or [sub]
            job = register_sub_job(sub_job_key(item or "", subs_want))
            threading.Thread(target=subs_prepare_bg,
                             args=(cands, src_file, min_cues, job,
                                   (part.get("duration") or 0) / 1000),
                             daemon=True).start()
            sub_pending = True
    with sessions_lock:
        # misma clave = mismo stream (típico: seek reencolando). La sesión
        # vieja ya nadie la consume: fuera ya
        key = f"{src}|{item}|{audio_want}|{subs_want}|{fmt}|{maxh}|{stag}"
        stale = [(s, pr) for s, pr in sessions.items() if session_keys.get(s) == key]
        for s, _ in stale:
            sessions.pop(s, None)
            session_keys.pop(s, None)
        if len(sessions) >= config.MAX_SESSIONS:
            raise RuntimeError(f"proxy saturado ({config.MAX_SESSIONS} sesiones)")
        proc = subprocess.Popen(
            build_cmd(input_src, streams, video, audio, sub_file, maxh, fmt,
                      pgs_pad=pgs_pad, start=max(0.0, start),
                      # el AVI por HTTP no admite el corte por bytes (cae en
                      # mitad de GOP: basura → h264 sin SPS): seek decodificando
                      fast_seek=(part.get("container") or "").lower() != "avi",
                      # stream que ya reventó con las superficies NVDEC
                      # recortadas: decodificación por software de aquí en adelante
                      hwaccel=src not in _no_hwaccel),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        # uuid y no id(proc): al recolectarse un Popen muerto Python reutiliza
        # su dirección y el nuevo heredaba el sid del viejo → el finally del
        # stream anterior borraba del registro a la sesión nueva (huérfanos)
        sid = uuid.uuid4().hex
        sessions[sid] = proc
        session_keys[sid] = key
    for s, p in stale:
        threading.Thread(target=stop_session, args=(s, p), daemon=True).start()
    threading.Thread(target=drain_stderr, args=(proc, sid, src), daemon=True).start()
    headers = {
        "X-Audio-Lang": audio.get("languageTag") or audio.get("languageCode") or "",
        "X-Audio-Matched": "1" if audio_matched else "0",
        "X-Subs": "pending" if sub_pending else ("1" if sub_file or pgs_pad else "0"),
    }
    return proc, sid, headers


def stop_session(sid: str, proc):
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass
    with sessions_lock:
        sessions.pop(sid, None)
        session_keys.pop(sid, None)


def session_count() -> int:
    with sessions_lock:
        return len(sessions)
