#!/usr/bin/env python3
"""transcode-proxy — H.264/AAC a medida para reproductores "tontos" (TECHO5 Show).

GET /transcode?src=<url Plex /library/parts/... con token>&item=<ratingKey>
                &audio=es&subs=es [&fmt=ts|mp4] [&maxh=720]
    Elige pista de audio por idioma (fallback: la marcada por defecto),
    quema subtítulos de texto si hay en el idioma pedido, escala a maxh,
    saca MPEG-TS (por defecto) o fMP4 por pipe. Usa NVENC/NVDEC si hay GPU.

Notas Plex (verificado en 1.43): streamType 1=vídeo 2=audio 3=subtítulo;
`index` es el índice ABSOLUTO del stream en el contenedor (mapea 1:1 con
ffmpeg `0:<index>`); los subtítulos se descargan vía /library/streams/<id>?format=srt.

GET /health — estado, GPU y sesiones activas.
"""
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", "8098"))
DEF_MAXH = int(os.environ.get("MAXH", "720"))
VB = os.environ.get("VB", "2500k")
MAX_SESSIONS = int(os.environ.get("MAX_SESSIONS", "4"))
CACHE_DIR = os.environ.get("SUBCACHE", "/subcache")
os.makedirs(CACHE_DIR, exist_ok=True)

VID, AUD, SUB = 1, 2, 3
# idioma pedido -> códigos ISO-639-2/1 a cazar en languageCode/languageTag
LANG = {"es": ("spa", "es"), "en": ("eng", "en"), "fr": ("fre", "fr"),
        "de": ("ger", "de"), "it": ("ita", "it"), "pt": ("por", "pt"),
        "ja": ("jpn", "ja"), "ca": ("cat", "ca")}
TEXT_SUBS = {"subrip", "ass", "ssa", "srt", "webvtt", "mov_text"}

sessions = {}
sessions_lock = threading.Lock()
GPU = {"nvenc": False, "note": "sin test"}


def probe_gpu():
    """Comprueba si este contenedor puede usar NVENC (y por tanto NVDEC)."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "color=c=black:s=64x64:d=0.1", "-c:v", "h264_nvenc",
             "-f", "null", "-"], capture_output=True, timeout=30)
        if r.returncode == 0:
            GPU.update(nvenc=True, note="h264_nvenc OK")
        else:
            GPU.update(nvenc=False, note="sin NVENC: " + r.stderr.decode()[-160:])
    except Exception as e:
        GPU.update(nvenc=False, note=f"error: {e}")


def get_json(url, timeout=15):
    req = urllib.request.Request(url,
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def get_bytes(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


sub_locks = {}


def extract_sub(path, index, dest):
    """Extrae un subtítulo embebido a SRT (lectura completa del fichero)."""
    tmp = dest + ".tmp"
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                        "-i", path, "-map", f"0:{index}", "-c:s", "srt",
                        "-f", "srt", "-y", tmp],
                       capture_output=True, timeout=900)
    if r.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise RuntimeError("fallo extrayendo subs: " + r.stderr.decode()[-160:])
    os.replace(tmp, dest)


def cached_sub(sub, local, base, tok):
    """Devuelve ruta SRT del stream `sub`, extrayéndola/cacheándola si hace falta."""
    cache = os.path.join(CACHE_DIR, f"{sub['id']}.srt")
    lock = sub_locks.setdefault(sub["id"], threading.Lock())
    with lock:
        if os.path.exists(cache) and os.path.getsize(cache) > 0:
            return cache
        if local and os.path.exists(local):
            extract_sub(local, sub["index"], cache)
        else:  # sin acceso al fichero: probar el endpoint de Plex (muerto en 1.43)
            t = f"&X-Plex-Token={tok}" if tok else ""
            with open(cache + ".tmp", "wb") as f:
                f.write(get_bytes(f"{base}/library/streams/{sub['id']}?format=srt{t}"))
            os.replace(cache + ".tmp", cache)
    return cache


def sub_cached(sub):
    cache = os.path.join(CACHE_DIR, f"{sub['id']}.srt")
    return cache if (os.path.exists(cache) and os.path.getsize(cache) > 0) else None


def extract_bg(sub, local):
    """Extrae subs en segundo plano: la primera reproducción irá sin ellos,
    las siguientes ya los tendrán en caché (no hacemos esperar al reproductor)."""
    try:
        cache = os.path.join(CACHE_DIR, f"{sub['id']}.srt")
        lock = sub_locks.setdefault(sub["id"], threading.Lock())
        with lock:
            if not (os.path.exists(cache) and os.path.getsize(cache) > 0):
                extract_sub(local, sub["index"], cache)
    except Exception as e:
        sys.stderr.write(f"extract_bg {sub['id']} falló: {e}\n")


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
    subs = [s for s in streams if s.get("streamType") == SUB
            and s.get("codec") in TEXT_SUBS and lang_ok(s, want)]
    # preferir subtítulo completo: el "forzado" solo trae textos en pantalla
    for s in subs:
        if not s.get("forced"):
            return s
    return subs[0] if subs else None


def build_cmd(src, streams, video, audio, sub_file, maxh, fmt):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning"]
    if GPU["nvenc"]:
        cmd += ["-hwaccel", "cuda"]
    cmd += ["-analyzeduration", "20000000", "-probesize", "20000000",
            "-rw_timeout", "20000000", "-i", src]
    cmd += ["-map", f"0:{video['index']}", "-map", f"0:{audio['index']}",
            "-sn", "-dn", "-map_chapters", "-1"]
    vf = []
    if (video.get("height") or 0) > maxh:
        vf.append(f"scale=-2:{maxh}")
    if sub_file:
        vf += ["format=yuv420p", f"subtitles=filename={sub_file}"]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    if GPU["nvenc"]:
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr",
                "-b:v", VB, "-maxrate", VB, "-bufsize", "6000k"]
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


def drain_stderr(proc, sid):
    for line in iter(proc.stderr.readline, b""):
        sys.stderr.write(f"[ffmpeg {sid}] {line.decode(errors='replace')}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            with sessions_lock:
                self._json(200, {"ok": True, "gpu": GPU, "sessions": len(sessions)})
            return
        if u.path != "/transcode":
            self._json(404, {"error": "rutas: /transcode, /health"})
            return
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        src = q.get("src")
        if not src:
            self._json(400, {"error": "falta src"})
            return
        fmt = q.get("fmt", "ts")
        maxh = int(q.get("maxh", DEF_MAXH))
        sub_file = proc = sid = headers_sent = None
        try:
            part = part_from_src(src, q.get("item"))
            streams = part.get("Stream", [])
            video = next((s for s in streams if s.get("streamType") == VID), None)
            if video is None:
                raise ValueError("el part no tiene pista de vídeo")
            audio, audio_matched = pick_audio(streams, q.get("audio", ""))
            # si el fichero está montado aquí (mismo path que ve Plex), mejor
            # lectura local que HTTP
            local = part.get("file")
            input_src = local if (local and os.path.exists(local)) else src
            sub = pick_sub(streams, q.get("subs", ""))
            sub_pending = False
            if sub:
                sub_file = sub_cached(sub)
                if sub_file is None and local and os.path.exists(local):
                    # no bloquear el stream: extraer en background, sin subs esta vez
                    threading.Thread(target=extract_bg, args=(sub, local), daemon=True).start()
                    sub_pending = True
                elif sub_file is None:
                    sub_file = cached_sub(sub, local, part["_base"], part["_tok"])
                    if os.path.getsize(sub_file) == 0:
                        sub_file = None
            with sessions_lock:
                if len(sessions) >= MAX_SESSIONS:
                    raise RuntimeError(f"proxy saturado ({MAX_SESSIONS} sesiones)")
            proc = subprocess.Popen(
                build_cmd(input_src, streams, video, audio, sub_file, maxh, fmt),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            sid = str(id(proc))
            threading.Thread(target=drain_stderr, args=(proc, sid), daemon=True).start()
            with sessions_lock:
                sessions[sid] = proc
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t" if fmt == "ts" else "video/mp4")
            self.send_header("X-Audio-Lang", audio.get("languageTag")
                             or audio.get("languageCode") or "")
            self.send_header("X-Audio-Matched", "1" if audio_matched else "0")
            self.send_header("X-Subs", "pending" if sub_pending else ("1" if sub_file else "0"))
            self.end_headers()
            headers_sent = True
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # el cliente se fue (stop): lo normal
        except Exception as e:
            sys.stderr.write(f"ERROR {self.address_string()}: {e}\n")
            if not headers_sent:
                try:
                    self._json(502, {"error": str(e)})
                except Exception:
                    pass
        finally:
            if proc:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
                with sessions_lock:
                    sessions.pop(sid, None)
            if sub_file and not sub_file.startswith(CACHE_DIR) and os.path.exists(sub_file):
                os.unlink(sub_file)


def main():
    probe_gpu()
    sys.stderr.write(f"transcode-proxy escuchando en :{PORT} | GPU: {GPU}\n")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
