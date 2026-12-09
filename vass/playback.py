"""F2: resolver ítems a URL jugable y lanzar reproductores vía Home Assistant.

Flujo: la SPA pide play(player, target) → resolvemos si el reproductor puede
direct-play (URL cruda de Plex/fichero/Dispatcharr) o si toca proxy
(/transcode o relay propio) → call_service al action ESPHome del reproductor
con {url, title} → queda una PlaybackSession.
"""
import asyncio
import glob
import json
import logging
import os
import re
import subprocess
import time
import uuid
from urllib.parse import quote, urlparse

import httpx
from fastapi import HTTPException
from sqlmodel import Session, select

from . import config, darrvod, dispatcharr, ha, landmines, players, plex, remuxcache, settings, watch
from .db import Library, PlaybackSession, Player, Source, utcnow

log = logging.getLogger("vass.playback")

# códecs que el navegador digiere nativamente (Chrome/Chromium de escritorio)
BROWSER_SAFE_VIDEO = {"h264", "vp8", "vp9", "av1"}
BROWSER_SAFE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac", "alac",
                      "ac3", "eac3"}
# …pero dentro de un MKV crudo el demuxer de Chrome ignora AC-3/E-AC3 (los
# digiere en MP4/TS): una copia VOD con esas pistas en su MKV sale muda por
# muy "seguro" que parezca el códec. Para el directo de VOD manda esta lista.
MKV_BROWSER_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}


def probe_av(path) -> dict:
    """Códecs + contenedor + duración del fichero con ffprobe:
    {video: str|None, audio: [str], width: int, duration: float,
     container: str, pix_fmt: str}. Si ffprobe falla devolvemos {} y asumimos
     directo (mejor que bloquear)."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,pix_fmt,transfer_characteristics"
             ":format=format_name,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15)
        data = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    from .players import norm_container
    streams = data.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    auds = [s.get("codec_name") for s in streams if s.get("codec_type") == "audio"]
    try:
        dur = float(data.get("format", {}).get("duration", 0) or 0)
    except ValueError:
        dur = 0.0
    return {"video": vstream.get("codec_name"), "audio": [a for a in auds if a],
            "width": vstream.get("width") or 0, "duration": dur,
            "container": norm_container(data.get("format", {}).get("format_name") or ""),
            "pix_fmt": vstream.get("pix_fmt") or "",
            "hdr": (vstream.get("transfer_characteristics") or "").lower()
            in ("smpte2084", "arib-std-b67")}


def vass_base(request=None) -> str:
    """Base URL con la que los reproductores nos ven (ojo: no la del navegador
    si VASS está tras otro host). VASS_PUBLIC_URL la fija; si no, la del request."""
    if config.PUBLIC_URL:
        return config.PUBLIC_URL
    if request is not None:
        return str(request.base_url).rstrip("/")
    return "http://127.0.0.1:8098"


def stream_base(player, request) -> str:
    """Base para las URLs de stream. El navegador SIEMPRE usa el origen con el
    que cargó la página: si le damos otra (PUBLIC_URL con otro host) el fetch
    del stream es cross-origin y el navegador lo bloquea (mpegts.js muere con
    «Failed to fetch»). Los reproductores externos no tienen origen: para
    ellos sí hace falta PUBLIC_URL."""
    if player.kind == "browser" and request is not None:
        return str(request.base_url).rstrip("/")
    return vass_base(request)


# --- resolución de targets ---

async def _resolve_plex(db: Session, request, target: dict,
                        player: Player, audio: str, subs: str,
                        caps: dict | None = None,
                        force_proxy: bool = False) -> dict:
    lib = db.get(Library, int(target["lib_id"]))
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "librería sin conexión guardada")
    from .routers.plex import client_id
    d = await plex.get_item(base, tok, client_id(), str(target["rating_key"]))
    if d.get("kind") == "show":
        # «pon la serie X» por voz: la serie no tiene media propia — resolver
        # al próximo episodio sin ver (orden cronológico de allLeaves), y si
        # ya lo viste todo, al primero
        leaves = await plex.get_all_leaves(base, tok, client_id(),
                                           str(target["rating_key"]))
        if not leaves:
            raise HTTPException(404, "la serie no tiene episodios en Plex")
        ep = next((e for e in leaves if not e["viewCount"]), leaves[0])
        d = await plex.get_item(base, tok, client_id(), str(ep["ratingKey"]))
    medias = d.get("media") or []
    if not medias:
        raise HTTPException(404, "el ítem no tiene medios")
    # como el script HA: con audio/subs pedidos siempre proxy; si no, directo
    # si el perfil lo admite, si no proxy con el primer media. force_proxy lo
    # usa el seek sobre un ítem que estaba en directo (el aparato no sabe
    # saltar dentro del fichero: el salto lo da el proxy con start=)
    want_proxy = force_proxy or bool(audio or subs) or not players.can_direct_play(player, medias[0])
    media = medias[0]
    part = (media.get("parts") or [{}])[0]
    key = part.get("key") or f"/library/parts/{part.get('id')}/file.{part.get('container', 'mkv')}"
    src = f"{base}{key}?X-Plex-Token={tok}"
    title = d.get("title") or "¿?"
    if d.get("year"):
        title += f" ({d['year']})"
    if d.get("kind") == "episode":
        title = f"{d.get('grandparentTitle', '')} {d.get('parentTitle', '')} " \
                f"E{d.get('index')}: {d.get('title')}".strip()
    # ficha para la UI de HA: tipo, serie, episodio y carátula (en episodios
    # manda la del SHOW: el thumb de Plex es un fotograma suelto)
    ep = d.get("kind") == "episode"
    meta = {"watch_kind": d.get("kind") or "",
            "show": (d.get("grandparentTitle") or "") if ep else "",
            "season": d.get("parentIndex") if ep else None,
            "ep": d.get("index") if ep else None,
            "thumb": ((d.get("grandparentThumb") if ep else "")
                      or d.get("thumb") or ""),
            "lib_id": lib.id, "rating_key": str(d.get("ratingKey") or "")}
    # navegador sin subs quemadas: evitar el transcode siempre que podamos
    if player.kind == "browser" and not subs:
        prof = players.profile_of(player)
        safe_v = set((caps or {}).get("video") or []) or set(prof.get("direct_video", []))
        safe_a = set((caps or {}).get("audio") or []) or set(prof.get("direct_audio", []))
        vcodec = media.get("videoCodec")
        streams = part.get("audio_streams") or []
        chosen = None
        if audio:
            chosen = next((s for s in streams if s.get("languageTag") == audio), None)
        if chosen is None:
            chosen = next((s for s in streams if s.get("selected") or s.get("default")),
                          streams[0] if streams else None)
        acodec = (chosen or {}).get("codec")
        dur = (d.get("duration") or 0) / 1000
        # el contenedor también manda: un h264 dentro de un AVI no lo desmonta
        # Chrome de forma nativa (el remux a fMP4 sí lo digiere)
        cont = players.norm_container(part.get("container") or "")
        cont_ok = players.container_ok(player, cont) and \
            not landmines.hit(player.kind, cont, vcodec or "")
        if cont_ok and vcodec in safe_v and (acodec is None or acodec in safe_a):
            # directo puro: Plex selecciona la pista con audioStreamID
            url = src
            if chosen and chosen.get("id"):
                url += f"&audioStreamID={chosen['id']}"
            return {"url": url, "title": title, "via": "direct", "duration": dur,
                    "meta": meta}
        if vcodec in safe_v:
            # el vídeo vale pero el navegador no digiere el audio: remux
            # (vídeo copiado + audio AAC), barato y sin saltos
            url = (f"{stream_base(player, request)}/play/plex/{lib.id}/{d.get('ratingKey')}"
                   f"?audio={audio}")
            return {"url": url, "title": title, "via": "remux", "duration": dur,
                    "meta": meta,
                    "cacheKey": remuxcache.key_for(f"plex:{lib.id}:{d.get('ratingKey')}:{audio}")}
    if want_proxy:
        prof = players.profile_of(player)
        maxh = prof.get("maxh", 720)
        # sin NVENC (CPU puro) 1080p no mantiene el tiempo real → recortamos
        from .transcode import core as tcore
        if not tcore.GPU.get("nvenc"):
            maxh = min(maxh, 720)
        url = (f"{stream_base(player, request)}/transcode?src={quote(src, safe='')}"
               f"&item={d.get('ratingKey')}&audio={audio}&subs={subs}"
               f"&maxh={maxh}&s={uuid.uuid4().hex[:8]}")
        via = "proxy"
        # avisar si los subs pedidos aún no están extraídos: esta reproducción
        # irá sin ellos (se están extrayendo en background para la próxima)
        if subs:
            if subs.isdigit():  # pista exacta pedida por id de Plex
                pick = next((s for s in (part.get("subtitle_streams") or [])
                             if str(s.get("id")) == subs), None)
                ready = bool(pick and tcore.sub_cached(pick))
            else:
                cand = [s for s in (part.get("subtitle_streams") or [])
                        if (s.get("languageTag") or "").startswith(subs)
                        and s.get("codec") in tcore.TEXT_SUBS]
                cand = [s for s in cand if not s.get("forced")] or cand
                pick = cand[0] if cand else None
                # como pick_sub: basta con que alguna candidata cacheada
                # parezca completa (pocos cues = SRT de señales)
                min_cues = max(10, (d.get("duration") or 0) // 120000)
                ready = any((h := tcore.sub_cached(s)) and
                            tcore.sub_cue_count(h) >= min_cues for s in cand)
            if pick and not ready:
                return {"url": url, "title": title, "via": via,
                        "duration": (d.get("duration") or 0) / 1000,
                        "meta": meta, "subsPending": True}
    else:
        url, via = src, "direct"
    return {"url": url, "title": title, "via": via,
            "duration": (d.get("duration") or 0) / 1000, "meta": meta}


async def _resolve_file(db: Session, request, target: dict, player: Player,
                        audio: str = "", subs: str = "",
                        caps: dict | None = None,
                        force_norm: bool = False) -> dict:
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "fuente no encontrada")
    path = str(target["path"]).strip("/")
    if not path:
        raise HTTPException(400, "ruta vacía")
    title = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    url = f"{stream_base(player, request)}/files/{src.id}/{quote(path)}"
    # ffprobe siempre que podamos: da la duración (la barra del Show la
    # necesita para existir) y los códecs para decidir normalización
    from pathlib import Path
    from . import fsutil
    cfg = json.loads(src.config_json or "{}")
    try:
        root = Path(cfg["path"]) if src.kind == "local" else fsutil.mount_point(src.id)
        real = fsutil.safe_join(root, path)
        av = probe_av(real)
    except (ValueError, OSError):
        real, av = None, {}
    dur = av.get("duration", 0.0)
    # --- pistas pedidas (audio por índice/tag, subtítulo por id/tag) ---
    # El audio y los subs exigen pasar por ffmpeg: el audio se re-codifica a
    # AAC y el subtítulo se quema (el filtro compone: no cabe stream copy).
    from .preheat import _probe_auds, _probe_subs
    from .transcode import core as tcore
    sub_id = ""
    aud_idx = None
    if real and (subs or audio):
        try:
            tracks = _probe_subs(str(real))["subs"]
        except Exception:
            tracks = []
        if subs:
            # solo pistas de TEXTO: las PGS necesitan el sub2video del proxy
            text = [t for t in tracks if t.get("codec") in tcore.TEXT_SUBS]
            sub_id = next((t["id"] for t in text if t["id"] == subs), "")
            if not sub_id:
                # por idioma: las no forzadas primero (las forzadas suelen ser
                # solo tarjetas de texto: elegirlas parece "subs que no van")
                lang = [t for t in text
                        if (t.get("languageTag") or "").startswith(subs)]
                lang.sort(key=lambda t: bool(t.get("forced")))
                sub_id = lang[0]["id"] if lang else ""
        if audio:
            try:
                auds = _probe_auds(str(real))
            except Exception:
                auds = []
            a = next((t for t in auds if str(t["aindex"]) == audio), None)
            if not a:
                lang = [t for t in auds
                        if (t.get("languageTag") or "").startswith(audio)]
                lang.sort(key=lambda t: -bool(t.get("default")))
                a = lang[0] if lang else None
            if a:
                aud_idx = a["aindex"]
    if sub_id or aud_idx is not None:
        mode = "va" if sub_id else "aa"
        if player.kind == "browser" and mode == "aa" and av:
            safe_v = set((caps or {}).get("video") or []) or BROWSER_SAFE_VIDEO
            if av.get("video") and av["video"] not in safe_v:
                mode = "va"          # vídeo que el navegador no digiere
        url += f"?stream={mode}&aud={-1 if aud_idx is None else aud_idx}"
        if mode == "va":
            # el horno escala a la altura del perfil del aparato (no al 1080
            # genérico: el tone-map HDR en CPU solo aguanta el directo abajo)
            url += f"&h={players.profile_of(player).get('maxh') or 720}"
            if av.get("hdr"):
                url += "&hdr=1"      # el horno necesita saberlo: sin tonemap
                                     # el HDR sale negrísimo en aparato tonto
        if sub_id:
            url += f"&sub={sub_id}"
        if player.kind != "browser":
            url += "&fmt=ts"         # el Show no digiere el fMP4 fragmentado
        r = {"url": url, "title": title, "via": "file", "duration": dur}
        if sub_id and not any(os.path.getsize(x) > 0 for x in glob.glob(
                os.path.join(config.CACHE_DIR, f"{sub_id}.*"))):
            r["subsPending"] = True  # aún sin extraer: esta vez irán sin
        return r
    # externo (Show y compañía): si el perfil no digiere los códecs del
    # fichero, o el contenedor no está en lo que el aparato sabe desmontar,
    # normalizamos por /files/ — el mismo criterio que el proxy con Plex, pero
    # sin proxy: va re-codifica vídeo a h264, aa solo el audio.
    # En TS siempre: el fMP4 fragmentado no lo traga todo el hardware tonto.
    # Sin sonda (ffprobe murió: NFS tosiendo, contenedor exótico) no se juega
    # el directo: la base garantizada h264+AAC+TS es lo único que va siempre.
    if player.kind != "browser":
        prof = players.profile_of(player)
        if not av:
            mode = "va"
        else:
            cont = av.get("container") or ""
            c_bad = (not players.container_ok(player, cont)
                     or landmines.hit(player.kind, cont, av.get("video") or ""))
            v_bad = bool(av.get("video")) and \
                av["video"] not in (prof.get("direct_video") or [])
            deep = bool(av.get("pix_fmt")) and av["pix_fmt"] not in players.SAFE_PIXFMTS
            a_bad = any(a not in (prof.get("direct_audio") or [])
                        for a in av.get("audio", []))
            wide = bool(prof.get("max_width")) and (av.get("width") or 0) > prof["max_width"]
            if not force_norm and not (v_bad or deep or c_bad or a_bad or wide):
                return {"url": url, "title": title, "via": "file", "duration": dur}
            # va = base garantizada (h264+AAC+TS); aa basta si lo único que
            # falla es el audio (el vídeo copiado ya es seguro para el aparato)
            mode = "aa" if (a_bad and not (v_bad or deep or c_bad or wide
                                           or force_norm)) else "va"
        url += f"?stream={mode}&fmt=ts"
        if mode == "va":
            url += f"&h={prof.get('maxh') or 720}"
            if av.get("hdr"):
                url += "&hdr=1"      # idem: el horno de /files tone-mapea
        return {"url": url, "title": title, "via": "file", "duration": dur}
    # para el navegador: si algún códec no lo digiere (DTS, MP2, HEVC…) o el
    # contenedor no está entre los demuxers nativos (AVI, FLV…), pedimos al
    # endpoint un stream normalizado (vídeo copiado o re-codificado)
    if player.kind == "browser" and av:
        safe_v = set((caps or {}).get("video") or []) or BROWSER_SAFE_VIDEO
        safe_a = set((caps or {}).get("audio") or []) or BROWSER_SAFE_AUDIO
        v_bad = bool(av.get("video")) and av["video"] not in safe_v
        a_bad = any(a not in safe_a for a in av.get("audio", []))
        cont = av.get("container") or ""
        c_bad = (not players.container_ok(player, cont)
                 or landmines.hit(player.kind, cont, av.get("video") or ""))
        mode = "va" if (v_bad or force_norm) else ("aa" if (a_bad or c_bad) else "")
        if mode:
            url += f"?stream={mode}"
            return {"url": url, "title": title, "via": "file", "duration": dur,
                    "cacheKey": remuxcache.key_for(f"file:{src.id}:{path}:{mode}:-1")}
    return {"url": url, "title": title, "via": "file", "duration": dur}


async def _resolve_darr(db: Session, request, target: dict,
                        player: Player) -> dict:
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind != "dispatcharr":
        raise HTTPException(404, "fuente dispatcharr no encontrada")
    cfg = json.loads(src.config_json or "{}")
    try:
        chans = await dispatcharr.list_channels(cfg["url"], cfg["token"])
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise HTTPException(502, f"Dispatcharr respondió {e.response.status_code}")
        # JWT caducado: refrescar con las credenciales y persistirlo
        tok, cfg = await dispatcharr.refresh_token(cfg)
        src.config_json = json.dumps(cfg)
        db.commit()
        chans = await dispatcharr.list_channels(cfg["url"], tok)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Dispatcharr no responde: {e}")
    ch = next((c for c in chans if str(c["id"]) == str(target["channel_id"])), None)
    if not ch or not ch.get("uuid"):
        raise HTTPException(404, "canal no encontrado")
    # relay por VASS: el TS de Dispatcharr exige Bearer y el JWT caduca; el
    # reproductor solo ve nuestra URL de LAN. El audio siempre pasa a AAC
    # (muchos canales emiten MP2/AC-3 que Chrome no decodifica y que al Show
    # le renquea en TS), y el vídeo se normaliza según el darr_norm del
    # reproductor: el Show no traga los ~5 Mbps de un 1080p TDT por WiFi
    # (audio a saltos), el navegador sí copia tal cual.
    norm = players.darr_norm_of(player)
    url = (f"{stream_base(player, request)}/play/darr/{src.id}/{ch['uuid']}"
           f"?aa=1&ab={norm.get('ab', '160k')}")
    if norm.get("vh"):
        url += f"&vh={norm['vh']}"
        for k in ("vb", "vmr"):
            if norm.get(k):
                url += f"&{k}={norm[k]}"
    return {"url": url, "title": ch["name"], "via": "darr"}


async def _resolve_darr_vod(db: Session, request, target: dict,
                            player: Player, audio: str = "",
                            subs: str = "", force_norm: bool = False) -> dict:
    """VOD de Dispatcharr: relay por VASS (su proxy pide un JWT que caduca y el
    reproductor solo debe ver nuestra URL de LAN). Direct play por defecto
    (el MKV del proveedor tal cual); el relay mete el horno ffmpeg cuando
    hace falta: seek de aparatos sin Range, pista de audio elegida, o audio
    que el navegador no decodifica (E-AC3/DTS)."""
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind != "dispatcharr":
        raise HTTPException(404, "fuente dispatcharr no encontrada")
    ctype = target.get("ctype") or "movie"
    if ctype not in ("movie", "episode", "series"):
        raise HTTPException(400, "tipo de VOD desconocido")
    url = (f"{stream_base(player, request)}/play/darrvod/{src.id}/"
           f"{ctype}/{target['uuid']}")
    pr = None
    if ctype in ("movie", "episode"):
        try:
            pr = await darrvod.probe(db, src, ctype, target["uuid"])
        except Exception:          # noqa: BLE001 — sin sonda: directo y rezo
            pr = None
    q = []
    dur = int(target.get("dur") or 0) or (pr or {}).get("duration_s", 0)
    if dur:
        q.append(f"dur={dur}")
    oven = False
    apos = None
    if audio and pr:
        # la ficha manda índice de pista (darr) o idioma (Plex); ffmpeg mapa
        # por posición. Si la pista elegida es la por defecto no hace falta
        # el horno: el directo ya reproduce esa
        apos = next((i for i, a in enumerate(pr["audio"])
                     if str(a.get("index")) == str(audio)
                     or a.get("languageTag") == audio), None)
        if apos is not None and not pr["audio"][apos].get("default"):
            q.append(f"aindex={apos}")
            oven = True
    if subs and pr and player.kind != "browser":
        # en el navegador el subtítulo viaja de lado (<track> VTT, lo prepara
        # la ficha); el aparato tonto lo recibe quemado: posición de pista +
        # escala de normalización, porque quemar obliga a re-codificar el vídeo.
        # La ficha manda el id de pista (como en Plex); se acepta también el
        # idioma por si acaso
        pos = next((i for i, x in enumerate(pr["subs"])
                    if str(x.get("id")) == str(subs)
                    or x.get("languageTag") == subs), None)
        if pos is not None:
            q.append(f"sindex={pos}")
            q.append(f"vh={players.darr_norm_of(player).get('vh') or 540}")
            oven = True
    # vídeo que el aparato no decodifica (HEVC en el Show, VP9 en un media_player
    # conservador…) o mina aprendida: horno seguro a h264 con la altura del
    # perfil. Sin sonda no se decide: directo y rezo (autoheal recogerá el cuerpo)
    if pr:
        vinfo = pr.get("video") or {}
        vcodec = vinfo.get("codec") or ""
        prof = players.profile_of(player)
        bad_v = bool(vcodec) and vcodec not in (prof.get("direct_video") or [])
        deep = bool(vinfo.get("pix_fmt")) and \
            vinfo["pix_fmt"] not in players.SAFE_PIXFMTS
        mine = bool(vcodec) and landmines.hit(player.kind, "mkv", vcodec)
        if bad_v or deep or mine or force_norm:
            oven = True
            q.append("venc=1")
            if not any(x.startswith("vh=") for x in q):
                vh = players.darr_norm_of(player).get("vh")
                if vh:
                    q.append(f"vh={vh}")
    # la pista que va a sonar de verdad: la elegida, si no la por defecto,
    # y si no la primera
    eff = None
    if pr and pr["audio"]:
        eff = pr["audio"][apos] if apos is not None else \
            next((a for a in pr["audio"] if a.get("default")), pr["audio"][0])
    if player.kind == "browser" and eff and eff.get("codec") not in MKV_BROWSER_AUDIO:
        q.append("norm=1")         # E-AC3/DTS (y AC-3 en MKV): horno o silencio
        oven = True
    if oven:
        # el horno cambia el contenedor: el navegador recibe fMP4 y busca
        # re-lanzando con start= (webplayer lo sabe por este marcador)
        q.append("oven=1")
        if player.kind == "browser":
            q.append("fmp4=1")
        # canales de audio: cada reproductor declara su tope en darr_norm
        # (ac: 0 = tal cual). Solo se recorta si la fuente lo pasa, y el
        # bitrate escala con los canales finales (ab es la base estéreo)
        norm = players.darr_norm_of(player)
        cap = int(norm.get("ac") or 0)
        src_ch = int((eff or {}).get("channels") or 0)
        eff_ch = min(cap, src_ch) if cap and src_ch else (src_ch or cap)
        if cap and src_ch and eff_ch < src_ch:
            q.append(f"ac={eff_ch}")
        try:
            base = int(str(norm.get("ab") or "192k").lower().rstrip("k"))
        except ValueError:
            base = 192
        q.append(f"ab={base * max(1, -(-eff_ch // 2))}k")
    if q:
        url += "?" + "&".join(q)
    # la sesión guarda esta duración: sin ella la barra del aparato no pinta
    # el slider de seek (y el «quedan» del reanudar sale mudo)
    return {"url": url, "title": target.get("title") or "VOD",
            "via": "darrvod", "duration": dur}


async def resolve(db: Session, request, target: dict, player: Player,
                  audio: str = "", subs: str = "",
                  caps: dict | None = None, force_proxy: bool = False) -> dict:
    """URL jugable para un target en un reproductor. `force_proxy` es lo que
    usa autoheal tras un fallo en directo: saltarse el directo y resolver ya
    normalizado (proxy en Plex, stream=va en ficheros, horno en VOD)."""
    kind = target.get("kind")
    if kind == "plex":
        return await _resolve_plex(db, request, target, player, audio, subs,
                                   caps, force_proxy)
    if kind == "file":
        return await _resolve_file(db, request, target, player, audio, subs,
                                   caps, force_norm=force_proxy)
    if kind == "darr":
        return await _resolve_darr(db, request, target, player)
    if kind == "darrvod":
        return await _resolve_darr_vod(db, request, target, player, audio,
                                       subs, force_norm=force_proxy)
    if kind == "plugin":
        return await _resolve_plugin(request, target, player, audio, subs)
    raise HTTPException(400, f"target desconocido: {kind}")


# --- plugins: relay con cabeceras --------------------------------------------
# Un plugin resuelve a {url, headers}: el reproductor (navegador o aparato) no
# puede poner cabeceras a un stream, así que siempre pasamos por nuestro relay.
# El token opaco ES la credencial (los /play/* van sin sesión, como los de
# Dispatcharr); caduca para no dejar puertas abiertas indefinidas.

_PLUGIN_TTL = 12 * 3600          # h hasta que un token de relay caduca
_PLUGIN_MAX = 200                # tokens vivos (reciente manda)
_plugin_tokens: dict[str, dict] = {}


def _plugin_token(url: str, headers: dict, audio=None, subs=None) -> str:
    import secrets
    import time as _t
    now = _t.monotonic()
    dead = [k for k, v in _plugin_tokens.items() if now - v["ts"] > _PLUGIN_TTL]
    for k in dead:
        _plugin_tokens.pop(k, None)
    while len(_plugin_tokens) >= _PLUGIN_MAX:
        _plugin_tokens.pop(next(iter(_plugin_tokens)))
    tok = secrets.token_urlsafe(16)
    _plugin_tokens[tok] = {"url": url, "headers": headers or {}, "ts": now,
                           "audio": audio, "subs": subs}
    return tok


def plugin_relay(token: str) -> dict | None:
    """La entrada viva de un token de relay (None si caducó o no existió)."""
    import time as _t
    ent = _plugin_tokens.get(token)
    if not ent or _t.monotonic() - ent["ts"] > _PLUGIN_TTL:
        return None
    return ent


async def _resolve_plugin(request, target: dict, player: Player,
                          audio: str = "", subs: str = "") -> dict:
    from .plugins import registry
    provider = str(target.get("provider") or "")
    ref = str(target.get("ref") or "")
    if not provider or not ref:
        raise HTTPException(400, "un target de plugin necesita provider y ref")
    try:
        r = await registry.resolve(provider, ref)
    except LookupError as e:
        raise HTTPException(404, str(e))
    url = str(r.get("url") or "")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(502, "el plugin no devolvió una URL jugable")

    # pistas elegidas en la ficha: índice de la lista del master («0», «1»…)
    # o código de idioma; el relay lo traduce a DEFAULT= al reescribir la lista
    def _pick(v):
        v = str(v or "").strip()
        if not v:
            return None
        if v.lower() == "none":
            return "none"       # «sin subtítulos» explícito (ver _rewrite_hls)
        return int(v) if v.isdigit() else v

    tok = _plugin_token(url, r.get("headers") or {},
                        _pick(audio), _pick(subs))
    base = stream_base(player, request)
    is_hls = urlparse(url).path.lower().endswith(".m3u8")
    # la URL del relay lleva pista de formato: la SPA elige hls.js o <video>
    # sin tener que mirar dentro del relay
    # el Portal oficial (flag portal del descubrimiento) es un Android: come
    # HLS nativo y no digiere el fMP4 del remux; el Show con firmware techo5,
    # al revés — su add-on no traga el HLS del relay
    portal = bool(json.loads(getattr(player, "config_json", None) or "{}").get("portal"))
    if is_hls and player.kind == "techo5" and not portal:
        # el add-on techo5 no digiere el HLS del relay (parsea el master y se
        # queda ahí); con MP4 progresivo en cambio va perfecto: le servimos
        # el stream remuxeado por copia (ver serve_plugin_mp4)
        stream = f"{base}/play/plugin/{tok}/mp4"
    else:
        stream = f"{base}/play/plugin/{tok}{'?fmt=m3u8' if is_hls else ''}"
    return {"url": stream,
            "title": target.get("title") or ref,
            "via": "plugin",
            "duration": int(target.get("duration") or 0)}


# --- lanzamiento / parada / estado ---

def _split_service(dotted: str) -> tuple[str, str]:
    domain, _, service = dotted.partition(".")
    if not service:
        raise HTTPException(500, f"action de HA inválida: {dotted}")
    return domain, service


def _raise_unsupported(err, verb: str):
    """HA rechaza la orden porque el aparato no la soporta (típico: clientes
    Plex cuya sesión no empezó VASS: HA los ve pero no los manda). Traducir a
    algo accionable en vez de vomitar el error de validación."""
    if "does not support" in str(err):
        raise HTTPException(400, f"HA no puede {verb}: este aparato no admite esa "
                            "orden. Las sesiones de terceros (p. ej. clientes "
                            "Plex que reproduce otra persona) son de solo "
                            "lectura para VASS; si te estorba, bórralo de la "
                            "lista con el icono de la papelera.")
    raise HTTPException(502, f"HA no pudo {verb}: {err}")


async def _alive_check(label: str, *entities: str) -> None:
    """¿Viven estas entities de HA? HA SE COME EN SILENCIO un play_media (o un
    pause/volume) sobre una entity unavailable: sin esta comprobación el
    usuario ve «todo OK» y el aparato ni se entera (nos pasó con el Panel: la
    entity DLNA del Music Assistant llevaba días caída y VASS fingía reproducir).
    Con HA inaccesible no bloqueamos: el fallo real ya saldrá de la llamada."""
    ents = [e for e in entities if e]
    if not ents or not (ha.ha_url() and ha.ha_token()):
        return
    try:
        states = {e["entity_id"]: e.get("state", "")
                  for e in await ha.get_states(ha.ha_url(), ha.ha_token())}
    except ha.HAError:
        return
    dead = [e for e in ents if states.get(e) == "unavailable"]
    if dead:
        raise HTTPException(409, f"{label} está caído en Home Assistant "
                            f"({', '.join(dead)}): revisa su integración o "
                            "arranca el aparato antes de reproducir.")


async def _play_media_on(entity: str, url: str, title: str) -> None:
    """Ruta Android/DLNA: media_player.play_media, la puerta de siempre. Sirve
    también de respaldo cuando la firmware del aparato perdió el componente de
    vídeo (el Panel lo tuvo un tiempo y el descubrimiento lo ascendió a
    techo5; el ascenso no se deshace solo)."""
    await _alive_check(entity, entity)
    body = {"entity_id": entity,
            "media_content_id": url,
            "media_content_type": "video/mp4",
            "metadata": {"title": title}}
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(),
                              "media_player", "play_media", body)
    except ha.HAError as e:
        # Music Assistant no traga MIMEs («video/mp4» → 500 «data invalid»):
        # pide el tipo genérico «video», que entienden él y los DLNA genéricos
        if "invalid" not in str(e).lower():
            raise
        body["media_content_type"] = "video"
        await ha.call_service(ha.ha_url(), ha.ha_token(),
                              "media_player", "play_media", body)


async def _launch_on_ha(m: Player, url: str, title: str) -> None:
    """Lanzar la reproducción en un reproductor externo vía HA.

    Dos sabores según cómo se descubrió/creó: action de ESPHome (Shows
    TECHO5, reciben url+title) o media_player.play_media (genéricos)."""
    cfg = players.config_of(m)
    if cfg.get("media_player_entity") and not cfg.get("play_service"):
        await _play_media_on(cfg["media_player_entity"], url, title)
        return
    await _alive_check(m.name, cfg.get("state_sensor") or "")
    domain, service = _split_service(cfg.get("play_service", ""))
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service,
                              {"url": url, "title": title})
    except ha.HAError as e:
        # firmware vieja o aparato renombrado: el servicio que guardamos en su
        # día ya no existe en HA
        if "not found" in str(e):
            if cfg.get("media_player_entity"):
                # el aparato tuvo el componente de vídeo y lo perdió (el
                # descubrimiento lo ascendió a techo5): caer a la capa Android
                log.info("%s: %s.%s no existe, cayendo a media_player",
                         m.name, domain, service)
                await _play_media_on(cfg["media_player_entity"], url, title)
                return
            raise HTTPException(400, f"HA no conoce «{domain}.{service}»: la "
                f"firmware de {m.name} no trae el componente de vídeo "
                "(hace falta la versión con reproducción de vídeo, como la "
                "del Despacho). Actualiza la firmware del aparato.")
        raise


def group_members(db: Session, player: Player) -> list[Player]:
    """Miembros efectivos de un reproductor: uno mismo, o la lista si es grupo."""
    if player.kind != "group":
        return [player]
    cfg = players.config_of(player)
    return [p for p in (db.get(Player, i) for i in cfg.get("members", [])) if p]


def targets_of(db: Session, player: Player, extra=None) -> list[Player]:
    """A quién llega un mando: el reproductor, los miembros si es grupo, más
    los miembros efímeros que la barra lleva marcados (agrupación al vuelo
    estilo MA, que no crea ninguna entidad)."""
    base = group_members(db, player)
    if not extra:
        return base
    have = {b.id for b in base}
    extra = [p for p in (db.get(Player, i) for i in extra)
             if p and p.kind != "group" and p.id not in have]
    return base + extra


async def _play_group(db: Session, request, user_id: int, group: Player,
                      members: list[Player], target: dict, audio: str,
                      subs: str, caps: dict | None,
                      start: int = 0, watch_kind: str = "") -> dict:
    """Play a un grupo (entidad o efímero): resolvemos PARA CADA MIEMBRO (cada
    perfil traga una URL distinta: copia para el navegador, 540p para el Show)
    y lanzamos en paralelo — sin clock sync (TECHO5 no acepta offset), el
    desfase real es el de las llamadas, ~1 s. El miembro Web lo reproduce la
    propia SPA si el play salió de esa pestaña; desde fuera queda muda."""
    if not members:
        raise HTTPException(400, "el grupo no tiene miembros")
    ikey = watch.item_key_of(target)
    resolved = []
    for m in members:
        r = await resolve(db, request, target, m, audio, subs, caps)
        if start > 0 and m.kind != "browser":
            r = await _started(db, request, target, m, r, start, audio, subs, caps)
        resolved.append((m, r))

    async def launch(m: Player, r: dict):
        await _launch_on_ha(m, r["url"], r["title"])

    externals = [(m, r) for m, r in resolved if m.kind != "browser"]
    if externals and not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "falta VASS_HA_URL/VASS_HA_TOKEN para controlar reproductores")
    errs = []
    failed: set[int] = set()
    if externals:
        outs = await asyncio.gather(*(launch(m, r) for m, r in externals),
                                     return_exceptions=True)
        for (m, _), o in zip(externals, outs):
            if isinstance(o, Exception):
                errs.append(f"{m.name}: {o}")
                failed.add(m.id)
        if len(errs) == len(externals):
            raise HTTPException(502, "ningún miembro del grupo respondió: " + "; ".join(errs))
    if start > 0:
        for m, r in externals:
            if m.id not in failed:
                prime_pos(m.id, r["title"], start)
    # sesiones: una por miembro lanzado con éxito (las viejas se dan por paradas)
    ok_members = [m for (m, _) in resolved
                  if m.kind == "browser" or m.id not in failed]
    # sincronizar arranque (ajuste groupSync): el navegador no arranca hasta
    # que las pantallas externas reporten movimiento — el Show bufferiza más
    # y sin esto la tele va un paso por detrás del portátil
    if (br_any := any(m.kind == "browser" for m, _ in resolved)) and externals \
            and settings.current().get("groupSync"):
        sensors = {m.id: players.config_of(m).get("state_sensor")
                   for m, _ in externals}
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                st = {e["entity_id"]: e.get("state")
                      for e in await ha.get_states(ha.ha_url(), ha.ha_token())}
            except Exception:
                break
            if all(st.get(s) in ("playing", "buffering", "loading")
                   for s in sensors.values() if s):
                break
            await asyncio.sleep(0.4)
    first = resolved[0][1]
    for m in ok_members:
        for old in db.exec(select(PlaybackSession).where(
                PlaybackSession.player_id == m.id,
                PlaybackSession.state == "playing")).all():
            old.state = "stopped"
            db.add(old)
        r = dict(next(rr for mm, rr in resolved if mm.id == m.id))
        db.add(PlaybackSession(user_id=user_id, player_id=m.id,
                               item_ref=f"{target.get('kind')}:{target}",
                               item_key=ikey, position_s=int(start or 0),
                               title=r["title"], via_proxy=r["via"] == "proxy",
                               stream_url=r["url"],
                               duration_s=int(r.get("duration") or 0)))
    db.commit()
    if ikey and start > 0:
        watch.touch(db, user_id, ikey, start, first.get("duration") or 0,
                    first["title"], watch_kind)
    out = {"ok": True, "title": first["title"], "via": first["via"],
           "player": group.name, "group": True, "item_key": ikey,
           "members": [m.name for m in ok_members],
           "duration": first.get("duration", 0)}
    if start > 0:
        out["start"] = int(start)
    br = next((r for m, r in resolved if m.kind == "browser"), None)
    if br:
        # esta pestaña es miembro: recibe SU resolución (copia directa si
        # puede; el relé de 540p es solo para el Show). Cada URL de proxy
        # lleva su token &s=, así que el navegador y el Show tienen sesiones
        # ffmpeg distintas y no se pisan al deduplicar
        out.update(browser=True, url=br["url"], via=br["via"], title=br["title"],
                   duration=br.get("duration", 0))
        if br.get("cacheKey"):
            out["cacheKey"] = br["cacheKey"]
    if errs:
        out["errors"] = errs
    return out


async def play(db: Session, request, user_id: int, player_id: int,
               target: dict, audio: str = "", subs: str = "",
               caps: dict | None = None, members: list[int] | None = None,
               start: int = 0, watch_kind: str = "") -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    targets = targets_of(db, player, members)
    if len(targets) > 1:
        return await _play_group(db, request, user_id, player, targets,
                                 target, audio, subs, caps, start, watch_kind)
    r = await resolve(db, request, target, player, audio, subs, caps)
    ikey = watch.item_key_of(target)
    if player.kind == "browser":
        # el reproductor es la propia SPA: no hay a quién llamar, devolvemos
        # la URL resuelta y el frontend monta su <video> con ella
        r["browser"] = True
    else:
        if not (ha.ha_url() and ha.ha_token()):
            raise HTTPException(503, "falta VASS_HA_URL/VASS_HA_TOKEN para controlar reproductores")
        if start > 0:
            r = await _started(db, request, target, player, r, start,
                               audio, subs, caps)
        try:
            await _launch_on_ha(player, r["url"], r["title"])
        except ha.HAError as e:
            raise HTTPException(502, f"HA no pudo lanzar la reproducción: {e}")
        if start > 0:
            # el reloj estimado del aparato arranca del punto reanudado
            prime_pos(player_id, r["title"], start)
    # la sesión anterior del reproductor se da por terminada
    for old in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == player_id,
            PlaybackSession.state == "playing")).all():
        old.state = "stopped"
        db.add(old)
    sess = PlaybackSession(user_id=user_id, player_id=player_id,
                           item_ref=f"{target.get('kind')}:{target}",
                           item_key=ikey,
                           title=r["title"], via_proxy=r["via"] == "proxy",
                           stream_url=r["url"],
                           duration_s=int(r.get("duration") or 0))
    if m := r.get("meta"):
        sess.watch_kind = m.get("watch_kind") or ""
        sess.show = m.get("show") or ""
        sess.season = m.get("season")
        sess.ep = m.get("ep")
        sess.thumb = m.get("thumb") or ""
    if start > 0:
        sess.position_s = int(start)
    db.add(sess)
    db.commit()
    if ikey and start > 0:
        # el arranque reanudado también cuenta (si no, cerrar a los 10 s no
        # dejaría punto de reanudación hasta el primer latido del job)
        watch.touch(db, user_id, ikey, start, sess.duration_s, r["title"],
                    watch_kind)
    out = {"ok": True, "title": r["title"], "via": r["via"],
           "player": player.name, "duration": r.get("duration", 0),
           "item_key": ikey}
    if start > 0:
        out["start"] = int(start)
    if r.get("browser"):
        out.update({"url": r["url"], "browser": True})
    if r.get("cacheKey"):
        out["cacheKey"] = r["cacheKey"]
    if r.get("subsPending"):
        out["subsPending"] = True
    return out


async def stop(db: Session, player_id: int, members: list[int] | None = None) -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    members = targets_of(db, player, members)
    if ha.ha_url() and ha.ha_token():
        async def one(m: Player):
            cfg = players.config_of(m)
            if cfg.get("stop_service"):
                domain, service = _split_service(cfg["stop_service"])
                try:
                    await ha.call_service(ha.ha_url(), ha.ha_token(),
                                          domain, service, {})
                except ha.HAError as e:
                    # firmware sin el componente de vídeo (Panel): parar por
                    # la capa Android si la hay
                    if "not found" not in str(e) or not cfg.get("media_player_entity"):
                        raise
                    await ha.call_service(ha.ha_url(), ha.ha_token(),
                                          "media_player", "media_stop",
                                          {"entity_id": cfg["media_player_entity"]})
            elif cfg.get("media_player_entity"):
                await ha.call_service(ha.ha_url(), ha.ha_token(),
                                      "media_player", "media_stop",
                                      {"entity_id": cfg["media_player_entity"]})
        stoppables = [m for m in members
                      if players.config_of(m).get("stop_service")
                      or players.config_of(m).get("media_player_entity")]
        outs = await asyncio.gather(*(one(m) for m in stoppables),
                                    return_exceptions=True)
        bad = [o for o in outs if isinstance(o, ha.HAError)]
        if bad and stoppables and len(bad) == len(stoppables):
            _raise_unsupported(bad[0], "parar")
    for s in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id.in_([m.id for m in members]),
            PlaybackSession.state == "playing")).all():
        # el punto por el que lo dejamos queda apuntado para la próxima
        watch.persist_session(db, s, s.position_s)
        s.state = "stopped"
        db.add(s)
    db.commit()
    return {"ok": True, "player": player.name}


async def _transport(db: Session, player_id: int, key: str, verb: str,
                     members: list[int] | None = None) -> dict:
    """Pausa/reanudar: una action de HA sin datos más (el Show las expone
    así). En grupos se propaga a los miembros que la soportan; si ninguna
    respuesta falla, 502, y los fallos parciales viajan en "errors"."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    targets = [m for m in targets_of(db, player, members)
               if players.config_of(m).get(key)
               or players.config_of(m).get("media_player_entity")]
    if not targets:
        raise HTTPException(400, f"{player.name} no soporta {verb}")
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "falta VASS_HA_URL/VASS_HA_TOKEN para controlar reproductores")
    await _alive_check(player.name,
                       *[players.config_of(m).get("media_player_entity")
                         or players.config_of(m).get("state_sensor") or ""
                         for m in targets])

    async def one(m: Player):
        cfg = players.config_of(m)
        if cfg.get(key):
            domain, service = _split_service(cfg[key])
            await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service, {})
        else:
            # genérico de HA sin actions propias: los servicios estándar
            svc = "media_pause" if key == "pause_service" else "media_play"
            await ha.call_service(ha.ha_url(), ha.ha_token(),
                                  "media_player", svc,
                                  {"entity_id": cfg["media_player_entity"]})

    outs = await asyncio.gather(*(one(m) for m in targets), return_exceptions=True)
    bad = [o for o in outs if isinstance(o, ha.HAError)]
    errs = [str(o) for o in bad]
    if bad and len(bad) == len(targets):
        _raise_unsupported(bad[0], verb)
    out = {"ok": True, "player": player.name}
    if errs:
        out["errors"] = errs
    return out


async def pause(db: Session, player_id: int, members: list[int] | None = None) -> dict:
    return await _transport(db, player_id, "pause_service", "pausar", members)


async def resume(db: Session, player_id: int, members: list[int] | None = None) -> dict:
    return await _transport(db, player_id, "resume_service", "reanudar", members)


async def set_volume(db: Session, player_id: int, level: float,
                     members: list[int] | None = None) -> dict:
    """Volumen de un reproductor externo: su config dice a qué entity de HA
    mandarle el volume_set (en el Show, el master media_player del TECHO5).
    En grupos se propaga el mismo nivel a los miembros que lo soportan."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    targets = [(m, players.config_of(m)["volume_entity"])
               for m in targets_of(db, player, members)
               if players.config_of(m).get("volume_entity")]
    if not targets:
        raise HTTPException(400, f"{player.name} no tiene entity de volumen")
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "falta VASS_HA_URL/VASS_HA_TOKEN para controlar reproductores")
    await _alive_check(player.name, *[e for _, e in targets])
    level = min(max(float(level), 0.0), 1.0)

    async def one(ent: str):
        await ha.call_service(ha.ha_url(), ha.ha_token(), "media_player",
                              "volume_set", {"entity_id": ent, "volume_level": level})

    outs = await asyncio.gather(*(one(e) for _, e in targets), return_exceptions=True)
    errs = [f"{m.name}: {o}" for (m, _), o in zip(targets, outs) if isinstance(o, Exception)]
    if len(errs) == len(targets):
        raise HTTPException(502, "HA no pudo ajustar el volumen: " + "; ".join(errs))
    out = {"ok": True, "player": player.name, "volume": level}
    if errs:
        out["errors"] = errs
    return out


# posición estimada de reproductores tontos: no reportan por dónde van, así
# que acumulamos tiempo de reloj mientras su sensor dice "playing" entre
# sondeo y sondeo de now_playing. Vive en memoria: un reinicio de VASS la
# devuelve a cero (cosmético: la barra del aparato real no se entera).
_pos: dict[int, dict] = {}


def _estimate_pos(player_id: int, state: str, title: str) -> int | None:
    now = time.time()
    e = _pos.get(player_id)
    # un seek relanza el vídeo y el sensor pasa por "loading": si lo tratáramos
    # como arranque nuevo la barra caería a 0 en cada salto. La ventana de
    # gracia (prime_pos) dice "esto sigue siendo la misma reproducción"
    seek_grace = bool(e) and (now - e.get("seek_ts", 0)) < 30
    if (state in ("idle", "asking", "") or not e or e.get("title") != title
            or (state == "loading" and not seek_grace)):
        e = {"title": title, "accum": 0.0}          # ítem nuevo o parado: a cero
    else:
        # solo cuenta el reloj en "playing": en buffering el aparato no avanza
        # (típico: los segundos de re-bufferize tras un seek)
        if e.get("state") == "playing":
            e["accum"] += max(0.0, now - e.get("ts", now))
    e["state"] = state
    e["ts"] = now
    _pos[player_id] = e
    return round(e["accum"]) if state in ("playing", "buffering", "paused") else None


def prime_pos(player_id: int, title: str, pos: float) -> None:
    """Tras un seek el reloj estimado debe arrancar del punto nuevo, no de
    cero: se planta aquí con la ventana de gracia del relanzamiento."""
    now = time.time()
    _pos[player_id] = {"title": title, "accum": float(pos),
                       "state": "buffering", "ts": now, "seek_ts": now}


def _seek_grace(player_id: int) -> bool:
    """True los segundos siguientes a un seek: el aparato está re-bufferizando,
    no parado — la web no debe colapsar a «nada en reproducción» mientras."""
    e = _pos.get(player_id)
    return bool(e) and (time.time() - e.get("seek_ts", 0)) < 20


def _target_from_ref(item_ref: str) -> dict | None:
    """Target guardado por play() en claro dentro de item_ref ("plex:{...}")."""
    import ast
    _, _, rest = item_ref.partition(":")
    try:
        t = ast.literal_eval(rest)
    except (ValueError, SyntaxError):
        return None
    return t if isinstance(t, dict) else None


def _with_start(url: str, position: int) -> str:
    """URL con start= fijado (se quita el de un seek anterior); vale también
    para URLs que no traían query (los /files/ crudos)."""
    url = re.sub(r"[&?]start=[^&]*", "", url)
    return url + f"{'&' if '?' in url else '?'}start={position}"


async def _started(db: Session, request, target: dict, player: Player,
                   r: dict, start: int, audio: str, subs: str,
                   caps: dict | None) -> dict:
    """Resuelto con un corte de arranque (reanudar en aparatos tontos, que no
    saben saltar solos): mismo recetario que _seek_one — si ya venía por proxy
    o transcode se le añade start=; si iba crudo (fichero normalizable) se
    pasa a stream copiado con start=; si iba directo de Plex se re-resuelve
    forzando proxy."""
    if start <= 0:
        return r
    url = r["url"]
    if "/transcode" in url:
        return dict(r, url=_with_start(url, start))
    if "/files/" in url:
        if "stream=" not in url:
            url += ("&" if "?" in url else "?") + "stream=aa"
        if "fmt=" not in url:
            url += "&fmt=ts"
        return dict(r, url=_with_start(url, start))
    r2 = await resolve(db, request, target, player, audio, subs, caps,
                       force_proxy=True)
    return dict(r2, url=_with_start(r2["url"], start))


async def _seek_one(db: Session, request, m: Player, position: int) -> bool:
    """Seek en un reproductor externo; devuelve si hubo que cambiar de
    directo a proxy. El aparato no puede saltar dentro del stream: se para y
    se relanza la misma URL con start= (el proxy mata la sesión ffmpeg vieja
    al nacer la nueva — misma clave, core.start_session)."""
    s = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == m.id,
        PlaybackSession.state == "playing").order_by(
        PlaybackSession.id.desc())).first()
    if not s:
        raise HTTPException(400, "nada en reproducción")
    url = s.stream_url or ""
    downgraded = False
    if "/play/darrvod" in url:
        # VOD de Dispatcharr: el relay hace el corte por su cuenta (-ss exacto)
        new_url = _with_start(url, position)
    elif "/play/darr" in url:
        raise HTTPException(400, "la TV en directo no se puede buscar")
    elif "/transcode" in url:
        new_url = _with_start(url, position)
    elif "/files/" in url:
        # fichero (local/NFS/CIFS): el corte lo pone el endpoint con -ss al
        # normalizar. Si iba crudo se pasa a stream=aa — vídeo COPIADO, cero
        # pérdida de imagen; solo el audio se re-codifica a AAC. En TS: el
        # Show no digiere el fMP4 fragmentado (moov vacío), y el TS es lo que
        # ya traga del proxy de toda la vida
        if "stream=" not in url:
            url += ("&" if "?" in url else "?") + "stream=aa"
        if "fmt=" not in url:
            url += "&fmt=ts"
        new_url = _with_start(url, position)
    else:
        # iba en directo: el aparato no sabe saltar en el fichero crudo, así
        # que el primer seek re-resuelve forzando proxy (baja algo la calidad)
        target = _target_from_ref(s.item_ref)
        if not target or target.get("kind") != "plex":
            raise HTTPException(400, "esta fuente no admite seek en este aparato")
        r = await resolve(db, request, target, m, "", "", None, force_proxy=True)
        new_url = _with_start(r["url"], position)
        downgraded = True
    cfg = players.config_of(m)
    if cfg.get("stop_service"):
        domain, service = _split_service(cfg["stop_service"])
        await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service, {})
    domain, service = _split_service(cfg.get("play_service", ""))
    await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service,
                          {"url": new_url, "title": s.title})
    s.stream_url = new_url
    s.position_s = position
    db.add(s)
    db.commit()
    prime_pos(m.id, s.title, position)
    return downgraded


async def seek(db: Session, request, player_id: int, position: int,
               members: list[int] | None = None) -> dict:
    """Seek en reproductores tontos (el Show): stop + relanzar con offset.
    En grupos se propaga a los miembros externos (cada uno con su URL); el
    navegador se mueve solo desde la SPA. El {downgraded} avisa de los que
    iban en directo y ahora van por proxy."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    targets = [m for m in targets_of(db, player, members) if m.kind != "browser"]
    if not targets:
        raise HTTPException(400, f"{player.name} no admite seek")
    if not (ha.ha_url() and ha.ha_token()):
        raise HTTPException(503, "falta VASS_HA_URL/VASS_HA_TOKEN para controlar reproductores")
    position = max(0, int(position))
    errs: list[str] = []
    downgraded = False
    for m in targets:
        try:
            downgraded = await _seek_one(db, request, m, position) or downgraded
        except HTTPException as e:
            errs.append(f"{m.name}: {e.detail}")
        except ha.HAError as e:
            errs.append(f"{m.name}: {e}")
    if len(errs) == len(targets):
        raise HTTPException(502, "no se pudo buscar: " + "; ".join(errs))
    out = {"ok": True, "player": player.name, "position": position}
    if downgraded:
        out["downgraded"] = True
    if errs:
        out["errors"] = errs
    return out


async def now_playing(db: Session) -> list[dict]:
    """Estado vivo por reproductor leyendo los sensores de HA (barato: un get_states)."""
    out = []
    states: dict[str, str] = {}
    vols: dict[str, float] = {}
    titles: dict[str, str] = {}
    if ha.ha_url() and ha.ha_token():
        try:
            for ent in await ha.get_states(ha.ha_url(), ha.ha_token()):
                eid = ent.get("entity_id", "")
                states[eid] = ent.get("state", "")
                a = ent.get("attributes") or {}
                vl = a.get("volume_level")
                if vl is not None:
                    vols[eid] = vl
                if a.get("media_title"):
                    titles[eid] = a["media_title"]
        except ha.HAError:
            pass
    entries: dict[int, dict] = {}
    for p in db.exec(select(Player).order_by(Player.id)).all():
        cfg = players.config_of(p)
        state = states.get(cfg.get("state_sensor", ""), "")
        title = states.get(cfg.get("title_sensor", ""), "")
        error = states.get(cfg.get("error_sensor", ""), "")
        vol_ent = cfg.get("volume_state") or cfg.get("volume_entity")
        # media_player genérico (descubierto): su propio entity es el sensor
        mp = cfg.get("media_player_entity")
        if mp and not cfg.get("state_sensor"):
            state = states.get(mp, "")
            title = titles.get(mp, "")
        # sesión viva del reproductor (la dejó play()): manda duración y da
        # sentido a la gracia del seek
        live = None
        if cfg.get("state_sensor") or mp:
            live = db.exec(select(PlaybackSession).where(
                PlaybackSession.player_id == p.id,
                PlaybackSession.state == "playing").order_by(
                PlaybackSession.id.desc())).first()
        # tras un seek el aparato pasa por loading/asking/idle unos segundos:
        # con sesión viva y dentro de la gracia se pinta como "buffering" —
        # está reproduciendo, solo está re-bufferizando el relanzamiento
        if (live and state not in ("playing", "paused", "buffering")
                and _seek_grace(p.id)):
            state = "buffering"
        pos = _estimate_pos(p.id, state, title) if cfg.get("state_sensor") else None
        # duración del ítem en reproducción: la sabe la sesión viva (la dejó
        # play()); así la barra funciona aunque quien reproduce esté en otro
        # sitio (voz, otro navegador, un curl…)
        dur = 0
        if state in ("playing", "paused", "buffering", "loading"):
            dur = live.duration_s if live else 0
        e = {**players.player_json(p),
             "ha_connected": bool(states),
             "state": state, "title": title, "error": error,
             "volume": vols.get(vol_ent) if vol_ent else None,
             "position": pos, "duration": dur or None,
             "playing": state in ("playing", "buffering"),
             "paused": state == "paused"}
        if live:
            # ficha de lo suena ahora (la dejó play()): la UI de HA pinta
            # con ella tipo de contenido, serie/episodio y carátula
            e.update(watch_kind=live.watch_kind or "", show=live.show or "",
                     season=live.season, ep=live.ep, thumb=live.thumb or "")
            if live.item_key.startswith("plex:"):
                _, _, librk = live.item_key.partition(":")
                lib_id, _, rk = librk.partition(":")
                e["lib_id"] = int(lib_id) if lib_id.isdigit() else None
                e["rating_key"] = rk
        entries[p.id] = e
        out.append(e)
    # los grupos no tienen sensor propio: su estado es el de sus miembros
    # (jugando si alguno juega, en pausa si todos los activos están en pausa)
    for p in db.exec(select(Player).where(Player.kind == "group")).all():
        e = entries.get(p.id)
        if not e:
            continue
        mem = [entries[i] for i in (players.config_of(p).get("members") or [])
               if i in entries]
        sts = [m["state"] for m in mem]
        e["state"] = ("playing" if any(s in ("playing", "buffering") for s in sts)
                      else "paused" if "paused" in sts else "")
        e["playing"] = e["state"] in ("playing", "buffering")
        e["paused"] = e["state"] == "paused"
        e["title"] = next((m["title"] for m in mem if m["title"]), "")
        e["position"] = next((m["position"] for m in mem
                              if m.get("position") is not None), None)
        e["duration"] = next((m["duration"] for m in mem if m.get("duration")), None)
        e["supports_pause"] = any(m["supports_pause"] for m in mem)
        e["supports_seek"] = any(m.get("supports_seek") for m in mem)
        e["supports_volume"] = any(m["supports_volume"] for m in mem)
        e["volume"] = next((m["volume"] for m in mem if m.get("volume") is not None), None)
        e["members"] = [m["name"] for m in mem]
    return out
