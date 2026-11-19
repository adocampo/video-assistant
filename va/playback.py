"""F2: resolver ítems a URL jugable y lanzar reproductores vía Home Assistant.

Flujo: la SPA pide play(player, target) → resolvemos si el reproductor puede
direct-play (URL cruda de Plex/fichero/Dispatcharr) o si toca proxy
(/transcode o relay propio) → call_service al action ESPHome del reproductor
con {url, title} → queda una PlaybackSession.
"""
import json
import subprocess
import time
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from sqlmodel import Session, select

from . import config, dispatcharr, ha, players, plex, remuxcache
from .db import Library, PlaybackSession, Player, Source, utcnow

# códecs que el navegador digiere nativamente (Chrome/Chromium de escritorio)
BROWSER_SAFE_VIDEO = {"h264", "vp8", "vp9", "av1"}
BROWSER_SAFE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac", "alac",
                      "ac3", "eac3"}


def probe_av(path) -> dict:
    """Códecs + duración del fichero con ffprobe:
    {video: str|None, audio: [str], duration: float}. Si ffprobe falla
    devolvemos {} y asumimos directo (mejor que bloquear)."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,codec_name:format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15)
        data = json.loads(r.stdout or "{}")
    except Exception:
        return {}
    streams = data.get("streams", [])
    vid = next((s.get("codec_name") for s in streams
                if s.get("codec_type") == "video"), None)
    auds = [s.get("codec_name") for s in streams if s.get("codec_type") == "audio"]
    try:
        dur = float(data.get("format", {}).get("duration", 0) or 0)
    except ValueError:
        dur = 0.0
    return {"video": vid, "audio": [a for a in auds if a], "duration": dur}


def va_base(request=None) -> str:
    """Base URL con la que los reproductores nos ven (ojo: no la del navegador
    si VA está tras otro host). VA_PUBLIC_URL la fija; si no, la del request."""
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
    return va_base(request)


# --- resolución de targets ---

async def _resolve_plex(db: Session, request, target: dict,
                        player: Player, audio: str, subs: str,
                        caps: dict | None = None) -> dict:
    lib = db.get(Library, int(target["lib_id"]))
    if not lib:
        raise HTTPException(404, "librería no encontrada")
    cfg = json.loads(lib.config_json or "{}")
    base, tok = cfg.get("base"), cfg.get("access_token")
    if not base or not tok:
        raise HTTPException(500, "librería sin conexión guardada")
    from .routers.plex import client_id
    d = await plex.get_item(base, tok, client_id(), str(target["rating_key"]))
    medias = d.get("media") or []
    if not medias:
        raise HTTPException(404, "el ítem no tiene medios")
    # como el script HA: con audio/subs pedidos siempre proxy; si no, directo
    # si el perfil lo admite, si no proxy con el primer media
    want_proxy = bool(audio or subs) or not players.can_direct_play(player, medias[0])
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
    # navegador sin subs quemadas: evitar el transcode siempre que podamos
    if player.kind == "browser" and not subs:
        prof = players.profile_of(player)
        safe_v = set((caps or {}).get("video")) or set(prof.get("direct_video", []))
        safe_a = set((caps or {}).get("audio")) or set(prof.get("direct_audio", []))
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
        if vcodec in safe_v and (acodec is None or acodec in safe_a):
            # directo puro: Plex selecciona la pista con audioStreamID
            url = src
            if chosen and chosen.get("id"):
                url += f"&audioStreamID={chosen['id']}"
            return {"url": url, "title": title, "via": "direct", "duration": dur}
        if vcodec in safe_v:
            # el vídeo vale pero el navegador no digiere el audio: remux
            # (vídeo copiado + audio AAC), barato y sin saltos
            url = (f"{stream_base(player, request)}/play/plex/{lib.id}/{d.get('ratingKey')}"
                   f"?audio={audio}")
            return {"url": url, "title": title, "via": "remux", "duration": dur,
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
               f"&maxh={maxh}")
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
                        "subsPending": True}
    else:
        url, via = src, "direct"
    return {"url": url, "title": title, "via": via,
            "duration": (d.get("duration") or 0) / 1000}


async def _resolve_file(db: Session, request, target: dict, player: Player,
                        caps: dict | None = None) -> dict:
    src = db.get(Source, int(target["src_id"]))
    if not src or src.kind not in ("local", "nfs", "cifs"):
        raise HTTPException(404, "fuente no encontrada")
    path = str(target["path"]).strip("/")
    if not path:
        raise HTTPException(400, "ruta vacía")
    title = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    url = f"{stream_base(player, request)}/files/{src.id}/{quote(path)}"
    dur = 0.0
    # para el navegador: si algún códec no lo digiere (DTS, MP2, HEVC…)
    # pedimos al endpoint un stream normalizado (vídeo copiado o re-codificado)
    if player.kind == "browser":
        from pathlib import Path
        from . import fsutil
        cfg = json.loads(src.config_json or "{}")
        try:
            root = Path(cfg["path"]) if src.kind == "local" else fsutil.mount_point(src.id)
            av = probe_av(fsutil.safe_join(root, path))
        except (ValueError, OSError):
            av = {}
        dur = av.get("duration", 0.0)
        if av:
            safe_v = set((caps or {}).get("video")) or BROWSER_SAFE_VIDEO
            safe_a = set((caps or {}).get("audio")) or BROWSER_SAFE_AUDIO
            v_bad = bool(av.get("video")) and av["video"] not in safe_v
            a_bad = any(a not in safe_a for a in av.get("audio", []))
            mode = "va" if v_bad else ("aa" if a_bad else "")
            if mode:
                url += f"?stream={mode}"
                return {"url": url, "title": title, "via": "file", "duration": dur,
                        "cacheKey": remuxcache.key_for(f"file:{src.id}:{path}:{mode}")}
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
    # relay por VA: el TS de Dispatcharr exige Bearer y el JWT caduca; el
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


async def resolve(db: Session, request, target: dict, player: Player,
                  audio: str = "", subs: str = "",
                  caps: dict | None = None) -> dict:
    kind = target.get("kind")
    if kind == "plex":
        return await _resolve_plex(db, request, target, player, audio, subs, caps)
    if kind == "file":
        return await _resolve_file(db, request, target, player, caps)
    if kind == "darr":
        return await _resolve_darr(db, request, target, player)
    raise HTTPException(400, f"target desconocido: {kind}")


# --- lanzamiento / parada / estado ---

def _split_service(dotted: str) -> tuple[str, str]:
    domain, _, service = dotted.partition(".")
    if not service:
        raise HTTPException(500, f"action de HA inválida: {dotted}")
    return domain, service


async def play(db: Session, request, user_id: int, player_id: int,
               target: dict, audio: str = "", subs: str = "",
               caps: dict | None = None) -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    r = await resolve(db, request, target, player, audio, subs, caps)
    if player.kind == "browser":
        # el reproductor es la propia SPA: no hay a quién llamar, devolvemos
        # la URL resuelta y el frontend monta su <video> con ella
        r["browser"] = True
    else:
        if not (config.HA_URL and config.HA_TOKEN):
            raise HTTPException(503, "falta VA_HA_URL/VA_HA_TOKEN para controlar reproductores")
        cfg = players.config_of(player)
        domain, service = _split_service(cfg.get("play_service", ""))
        try:
            await ha.call_service(config.HA_URL, config.HA_TOKEN, domain, service,
                                  {"url": r["url"], "title": r["title"]})
        except ha.HAError as e:
            raise HTTPException(502, f"HA no pudo lanzar la reproducción: {e}")
    # la sesión anterior del reproductor se da por terminada
    for old in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == player_id,
            PlaybackSession.state == "playing")).all():
        old.state = "stopped"
        db.add(old)
    sess = PlaybackSession(user_id=user_id, player_id=player_id,
                           item_ref=f"{target.get('kind')}:{target}",
                           title=r["title"], via_proxy=r["via"] == "proxy",
                           stream_url=r["url"],
                           duration_s=int(r.get("duration") or 0))
    db.add(sess)
    db.commit()
    out = {"ok": True, "title": r["title"], "via": r["via"],
           "player": player.name, "duration": r.get("duration", 0)}
    if r.get("browser"):
        out.update({"url": r["url"], "browser": True})
    if r.get("cacheKey"):
        out["cacheKey"] = r["cacheKey"]
    if r.get("subsPending"):
        out["subsPending"] = True
    return out


async def stop(db: Session, player_id: int) -> dict:
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    cfg = players.config_of(player)
    if cfg.get("stop_service") and config.HA_URL and config.HA_TOKEN:
        domain, service = _split_service(cfg["stop_service"])
        try:
            await ha.call_service(config.HA_URL, config.HA_TOKEN,
                                  domain, service, {})
        except ha.HAError as e:
            raise HTTPException(502, f"HA no pudo parar: {e}")
    for s in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == player_id,
            PlaybackSession.state == "playing")).all():
        s.state = "stopped"
        db.add(s)
    db.commit()
    return {"ok": True, "player": player.name}


async def _transport(db: Session, player_id: int, key: str, verb: str) -> dict:
    """Pausa/reanudar: una action de HA sin datos más (el Show las expone
    así). Reproductores sin la action devuelven 400, no un fallo raro."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    cfg = players.config_of(player)
    if not cfg.get(key):
        raise HTTPException(400, f"{player.name} no soporta {verb}")
    if not (config.HA_URL and config.HA_TOKEN):
        raise HTTPException(503, "falta VA_HA_URL/VA_HA_TOKEN para controlar reproductores")
    domain, service = _split_service(cfg[key])
    try:
        await ha.call_service(config.HA_URL, config.HA_TOKEN, domain, service, {})
    except ha.HAError as e:
        raise HTTPException(502, f"HA no pudo {verb}: {e}")
    return {"ok": True, "player": player.name}


async def pause(db: Session, player_id: int) -> dict:
    return await _transport(db, player_id, "pause_service", "pausar")


async def resume(db: Session, player_id: int) -> dict:
    return await _transport(db, player_id, "resume_service", "reanudar")


async def set_volume(db: Session, player_id: int, level: float) -> dict:
    """Volumen de un reproductor externo: su config dice a qué entity de HA
    mandarle el volume_set (en el Show, el master media_player del TECHO5)."""
    player = db.get(Player, player_id)
    if not player:
        raise HTTPException(404, "reproductor no encontrado")
    ent = players.config_of(player).get("volume_entity")
    if not ent:
        raise HTTPException(400, f"{player.name} no tiene entity de volumen")
    if not (config.HA_URL and config.HA_TOKEN):
        raise HTTPException(503, "falta VA_HA_URL/VA_HA_TOKEN para controlar reproductores")
    level = min(max(float(level), 0.0), 1.0)
    try:
        await ha.call_service(config.HA_URL, config.HA_TOKEN, "media_player",
                              "volume_set", {"entity_id": ent, "volume_level": level})
    except ha.HAError as e:
        raise HTTPException(502, f"HA no pudo ajustar el volumen: {e}")
    return {"ok": True, "player": player.name, "volume": level}


# posición estimada de reproductores tontos: no reportan por dónde van, así
# que acumulamos tiempo de reloj mientras su sensor dice "playing" entre
# sondeo y sondeo de now_playing. Vive en memoria: un reinicio de VA la
# devuelve a cero (cosmético: la barra del aparato real no se entera).
_pos: dict[int, dict] = {}


def _estimate_pos(player_id: int, state: str, title: str) -> int | None:
    now = time.time()
    e = _pos.get(player_id)
    if state in ("idle", "asking", "loading", "") or not e or e.get("title") != title:
        e = {"title": title, "accum": 0.0}          # ítem nuevo o parado: a cero
    else:
        if e.get("state") in ("playing", "buffering"):
            e["accum"] += max(0.0, now - e.get("ts", now))
    e["state"] = state
    e["ts"] = now
    _pos[player_id] = e
    return round(e["accum"]) if state in ("playing", "buffering", "paused") else None


async def now_playing(db: Session) -> list[dict]:
    """Estado vivo por reproductor leyendo los sensores de HA (barato: un get_states)."""
    out = []
    states: dict[str, str] = {}
    vols: dict[str, float] = {}
    if config.HA_URL and config.HA_TOKEN:
        try:
            for ent in await ha.get_states(config.HA_URL, config.HA_TOKEN):
                eid = ent.get("entity_id", "")
                states[eid] = ent.get("state", "")
                vl = (ent.get("attributes") or {}).get("volume_level")
                if vl is not None:
                    vols[eid] = vl
        except ha.HAError:
            pass
    for p in db.exec(select(Player)).all():
        cfg = players.config_of(p)
        state = states.get(cfg.get("state_sensor", ""), "")
        title = states.get(cfg.get("title_sensor", ""), "")
        error = states.get(cfg.get("error_sensor", ""), "")
        vol_ent = cfg.get("volume_state") or cfg.get("volume_entity")
        pos = _estimate_pos(p.id, state, title) if cfg.get("state_sensor") else None
        # duración del ítem en reproducción: la sabe la sesión viva (la dejó
        # play()); así la barra funciona aunque quien reproduce esté en otro
        # sitio (voz, otro navegador, un curl…)
        dur = 0
        if state in ("playing", "paused", "buffering", "loading"):
            s = db.exec(select(PlaybackSession).where(
                PlaybackSession.player_id == p.id,
                PlaybackSession.state == "playing").order_by(
                PlaybackSession.id.desc())).first()
            dur = s.duration_s if s else 0
        out.append({**players.player_json(p),
                    "ha_connected": bool(states),
                    "state": state, "title": title, "error": error,
                    "volume": vols.get(vol_ent) if vol_ent else None,
                    "position": pos, "duration": dur or None,
                    "playing": state in ("playing", "buffering"),
                    "paused": state == "paused"})
    return out
