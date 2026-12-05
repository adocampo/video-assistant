"""Perfiles de reproductor y registro de los_builtin.

El perfil describe qué puede reproducir el trasto **sin pasar por el proxy**:
codecs directos, ancho máximo… Si algo no encaja (o se piden audio/subs
concretos), la URL que se le manda ya viene de /transcode.
"""
import re

from sqlmodel import Session, select

from .db import Player

# add-on ESPHome que implementa el picker táctil (repo techo5-vass). Las
# acciones del aparato se llaman por `esphome.<slug>_addon_command` con
# {addon: PICK_ADDON, command: ..., args: <string JSON>}.
PICK_ADDON = "techo5-vass"

# codecs que el Show (ESPHome/TECHO5) digiere directamente — mismas listas
# que usa la integración de HA
#
# darr_norm: cómo se normaliza el TS de un canal de TV (Dispatcharr) para
# este reproductor. vh=0 copia el vídeo tal cual; vh=N re-codifica a N px de
# alto con tope de bitrate (vb nominal, vmr máximo) — el Show por WiFi no
# traga los ~5 Mbps de un 1080p TDT y el audio renquea. ab: bitrate de
# audio AAC. Cada reproductor puede sobreescribir esto (config_json) desde
# la UI; los valores del perfil son solo el default del kind.
#
# direct_containers: contenedores que el aparato sabe DESMONTAR tal cual. No
# basta con que el aparato decodifique los códecs: un Xvid dentro de un AVI le
# da «invalid data» al Show aunque mpeg4 esté en su lista de vídeo directo —
# el demuxer del trasto solo conoce MP4/MKV/TS/HLS. Sin esta comprobación,
# cualquier contenedor raro (avi, wmv, flv, ogm…) pasa el filtro de códecs y
# muere en el aparato. Vacío = nada en directo (genérico y grupos).
PROFILES: dict[str, dict] = {
    "techo5": {
        "label": "TECHO5 Show",
        "direct_video": ["h264", "msmpeg4v3", "mpeg4", "mpeg2video"],
        "direct_audio": ["aac", "mp3", "ac3", "eac3"],
        "direct_containers": ["mp4", "mov", "m4v", "mkv", "ts"],
        "max_width": 1920,
        "maxh": 720,          # el proxy escala a esta altura si hace falta
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    "generic": {
        "label": "Genérico",
        "direct_video": [],   # todo por proxy
        "direct_audio": [],
        "direct_containers": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    # la propia SPA: <video> nativo si encaja; si no, TS del proxy vía mpegts.js
    "browser": {
        "label": "Web",
        "direct_video": ["h264", "vp9", "av1"],
        # ac3/eac3 los decodifica Chrome en escritorio (probado con ficheros DD)
        "direct_audio": ["aac", "mp3", "opus", "vorbis", "flac", "alac",
                         "ac3", "eac3"],
        # demuxers nativos de Chrome/Chromium (el mkv lo traga con códecs
        # web-native dentro; el ts NO: ese va por mpegts.js, nunca crudo)
        "direct_containers": ["mp4", "mov", "m4v", "mkv", "webm"],
        "max_width": 3840,
        "maxh": 1080,
        "darr_norm": {"vh": 0, "ab": "160k", "ac": 0},
    },
    # media_player genérico de HA (descubierto): se le manda la URL con
    # media_player.play_media. Perfil conservador: solo h264+aac directo,
    # lo demás pasa por el proxy (Plex clients y TVs lo digieren bien).
    "ha": {
        "label": "Home Assistant",
        "direct_video": ["h264"],
        "direct_audio": ["aac", "mp3"],
        "direct_containers": ["mp4", "mov", "m4v", "mkv"],
        "max_width": 1920,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k", "ac": 2},
    },
    # grupo de pantallas: no reproduce por sí mismo, hace de abanico hacia
    # sus miembros (cada uno resuelve con SU perfil)
    "group": {
        "label": "Grupo",
        "direct_video": [],
        "direct_audio": [],
        "direct_containers": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "ab": "160k", "ac": 2},
    },
}

# pix_fmts de 8 bits 4:2:0: lo único que decodifica cualquier hardware tonto.
# Un h264 high10 (10 bits) pasa el filtro de códec y sale negro o a tirones.
SAFE_PIXFMTS = {"yuv420p", "yuvj420p"}


def norm_container(fmt: str) -> str:
    """El nombre de contenedor canónico, sea de ffprobe («matroska,webm»,
    «mov,mp4,m4a,3gp,3g2,mj2», «mpegts») o de Plex («mkv», «mp4», «avi»).
    '' si no lo reconocemos: desconocido nunca va en directo."""
    f = (fmt or "").strip().lower()
    if not f or f in ("hls", "applehttp"):
        return ""          # vacío o «el contenedor real es el de detrás»
    if "matroska" in f or f == "mkv":
        return "mkv"
    if f == "webm":
        return "webm"
    if f in ("mov", "m4v"):
        return f
    if f == "mp4" or f.startswith("mov,mp4"):
        return "mp4"
    if f in ("ts", "mpegts", "tsv"):
        return "ts"
    return f               # avi, wmv, flv, m2ts…: tal cual, y fuera de listas


def container_ok(p: Player, container: str) -> bool:
    """¿El aparato desmonta este contenedor tal cual? Desconocido = no."""
    prof = profile_of(p)
    allowed = prof.get("direct_containers")
    if allowed is None:      # perfiles viejos sin la clave: no bloquear
        return True
    c = norm_container(container)
    return bool(c) and c in allowed

# El Show (TECHO5/ESPHome): acciones ESPHome + sensores de estado
BUILTIN_PLAYERS = [
    # la pestaña del usuario: play() devuelve la URL y reproduce la SPA.
    # Es el único builtin de verdad: no vive en HA, nadie puede descubrirlo.
    # Los Show de ESPHome ya no están aquí — desde que hay descubrimiento automático
    # (hadiscover) es un reproductor normal y corriente: si se borra, se
    # descubre otra vez (o no, si el usuario lo descarta).
    {"name": "Web", "kind": "browser", "config": {}},
]


def seed_builtin(db: Session) -> None:
    """Crear los reproductores builtin si no existen (y refrescar su perfil
    si lo tenemos desincronizado de PROFILES por si acaso). En existentes
    solo se añaden claves de config que falten: los overrides del usuario
    (p. ej. darr_norm) nunca se pisan."""
    import json
    for spec in BUILTIN_PLAYERS:
        prof = json.dumps(PROFILES[spec["kind"]])
        exists = db.exec(select(Player).where(
            Player.name == spec["name"], Player.builtin == True)).first()  # noqa: E712
        if not exists:
            db.add(Player(name=spec["name"], kind=spec["kind"],
                          profile_json=prof,
                          config_json=json.dumps(spec["config"]),
                          builtin=True))
        else:
            changed = exists.profile_json != prof
            if changed:
                exists.profile_json = prof
            cfg = json.loads(exists.config_json or "{}")
            for k, v in spec["config"].items():
                if k not in cfg:
                    cfg[k] = v
                    changed = True
            if changed:
                exists.config_json = json.dumps(cfg)
                db.add(exists)
    # profile_json es solo la caché del perfil del kind (los overrides del
    # usuario viven en config_json): si el perfil evoluciona, se sincroniza
    # a TODOS los reproductores, builtin o creados a mano
    for p in db.exec(select(Player)).all():
        prof = PROFILES.get(p.kind)
        if prof:
            pj = json.dumps(prof)
            if p.profile_json != pj:
                p.profile_json = pj
                db.add(p)
    db.commit()


def profile_of(p: Player) -> dict:
    import json
    return json.loads(p.profile_json or "{}") or PROFILES.get(p.kind, PROFILES["generic"])


def config_of(p: Player) -> dict:
    import json
    return json.loads(p.config_json or "{}")


def darr_norm_of(p: Player) -> dict:
    """Normalización de TV para este reproductor: el default del perfil
    sobreescrito por lo que el usuario haya puesto (config_json sobrevive a
    los seed_builtin, que solo refrescan profile_json)."""
    norm = dict(profile_of(p).get("darr_norm") or {"vh": 540, "ab": "160k"})
    norm.update(config_of(p).get("darr_norm") or {})
    return norm


def clean_darr_norm(raw: dict) -> dict:
    """Valida/sanifica un darr_norm venido de la UI. Lanza ValueError."""
    out = {}
    vh = raw.get("vh")
    if vh not in (None, ""):
        try:
            vh = int(vh)
        except (TypeError, ValueError):
            raise ValueError("vh debe ser un número (0 = copiar vídeo)")
        if not 0 <= vh <= 2160:
            raise ValueError("vh fuera de rango (0–2160)")
        out["vh"] = vh
    for key in ("vb", "vmr", "ab"):
        val = raw.get(key)
        if val not in (None, ""):
            val = str(val).strip().lower()
            if not re.fullmatch(r"\d{1,6}k?", val):
                raise ValueError(f"{key} ha de ser tipo 2200k")
            out[key] = val
    ac = raw.get("ac")
    if ac not in (None, ""):
        try:
            ac = int(ac)
        except (TypeError, ValueError):
            raise ValueError("ac debe ser un número")
        if ac not in (0, 1, 2, 6, 8):
            raise ValueError("ac ha de ser 0 (original), 1, 2, 6 u 8")
        out["ac"] = ac
    return out


def can_direct_play(p: Player, media: dict) -> bool:
    """¿El reproductor traga este Media tal cual? (decisión a lo script HA,
    más lo que el script no miraba y mordimos: contenedor, bit-depth y minas
    aprendidas). Un códec en la lista no basta: si el demuxer del aparato no
    conoce el contenedor, el directo muere en el aparato con «invalid data»."""
    from . import landmines
    prof = profile_of(p)
    part = (media.get("parts") or [{}])[0]
    container = norm_container(part.get("container") or "")
    allowed = prof.get("direct_containers")
    # sin la clave en el perfil (caché vieja) no bloqueamos: seed_builtin la
    # sincroniza al arrancar; si falta, comportamiento clásico
    if allowed is not None and (not container or container not in allowed):
        return False
    vstreams = part.get("video_streams") or []
    if vstreams and (vstreams[0].get("bitDepth") or 8) > 8:
        return False       # h264 de 10 bits: el hardware tonto no lo traga
    if landmines.hit(p.kind, container, media.get("videoCodec") or ""):
        return False
    return (media.get("videoCodec") in prof["direct_video"]
            and media.get("audioCodec") in prof["direct_audio"]
            and (media.get("width") or 0) <= (prof["max_width"] or 0))


def player_json(p: Player) -> dict:
    cfg = config_of(p)
    out = {"id": p.id, "name": p.name, "kind": p.kind,
           "builtin": p.builtin, "profile": profile_of(p).get("label", p.kind),
           "darr_norm": darr_norm_of(p),
           "supports_pause": bool(cfg.get("pause_service")),
           "supports_volume": bool(cfg.get("volume_entity")),
           # seek en externos = stop + relanzar con start= vía play_service;
           # el navegador se maneja solo en la SPA
           "supports_seek": p.kind != "browser" and bool(cfg.get("play_service"))}
    # picker táctil: la puerta es la acción genérica del add-on techo5-vass
    # (el add-on corre sobre el firmware ESPHome). La acción dedicada
    # `<slug>_show_pick` del PR de core murió cuando el picker pasó a add-on;
    # quien llame pasa {addon, command: "pick", args: <string JSON>}.
    ps = str(cfg.get("play_service") or "")
    if ps.endswith("_play_video"):
        slug = ps.split(".")[-1][:-len("_play_video")]
        out["pick_service"] = f"esphome.{slug}_addon_command"
        out["pick_addon"] = PICK_ADDON
        out["supports_pick"] = True
    if p.kind == "group":
        out["members"] = cfg.get("members", [])
    return out


def clean_members(db: Session, ids) -> list[int]:
    """Valida la lista de miembros de un grupo. Lanza ValueError."""
    out = []
    for i in ids:
        try:
            p = db.get(Player, int(i))
        except (TypeError, ValueError):
            raise ValueError("miembro inválido")
        if not p:
            raise ValueError(f"el reproductor {i} no existe")
        if p.kind == "group":
            raise ValueError("un grupo no puede contener otro grupo")
        out.append(int(i))
    if not out:
        raise ValueError("el grupo necesita al menos un miembro")
    return out
