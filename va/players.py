"""Perfiles de reproductor y registro de los_builtin.

El perfil describe qué puede reproducir el trasto **sin pasar por el proxy**:
codecs directos, ancho máximo… Si algo no encaja (o se piden audio/subs
concretos), la URL que se le manda ya viene de /transcode.
"""
import re

from sqlmodel import Session, select

from .db import Player

# codecs que el Show (ESPHome/TECHO5) digiere directamente — mismas listas
# que el Jinja de script.plex_a_despacho
#
# darr_norm: cómo se normaliza el TS de un canal de TV (Dispatcharr) para
# este reproductor. vh=0 copia el vídeo tal cual; vh=N re-codifica a N px de
# alto con tope de bitrate (vb nominal, vmr máximo) — el Show por WiFi no
# traga los ~5 Mbps de un 1080p TDT y el audio renquea. ab: bitrate de
# audio AAC. Cada reproductor puede sobreescribir esto (config_json) desde
# la UI; los valores del perfil son solo el default del kind.
PROFILES: dict[str, dict] = {
    "techo5": {
        "label": "TECHO5 Show",
        "direct_video": ["h264", "msmpeg4v3", "mpeg4", "mpeg2video"],
        "direct_audio": ["aac", "mp3", "ac3", "eac3"],
        "max_width": 1920,
        "maxh": 720,          # el proxy escala a esta altura si hace falta
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k"},
    },
    "generic": {
        "label": "Genérico",
        "direct_video": [],   # todo por proxy
        "direct_audio": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k"},
    },
    # la propia SPA: <video> nativo si encaja; si no, TS del proxy vía mpegts.js
    "browser": {
        "label": "Web",
        "direct_video": ["h264", "vp9", "av1"],
        # ac3/eac3 los decodifica Chrome en escritorio (probado con ficheros DD)
        "direct_audio": ["aac", "mp3", "opus", "vorbis", "flac", "alac",
                         "ac3", "eac3"],
        "max_width": 3840,
        "maxh": 1080,
        "darr_norm": {"vh": 0, "ab": "160k"},
    },
    # media_player genérico de HA (descubierto): se le manda la URL con
    # media_player.play_media. Perfil conservador: solo h264+aac directo,
    # lo demás pasa por el proxy (Plex clients y TVs lo digieren bien).
    "ha": {
        "label": "Home Assistant",
        "direct_video": ["h264"],
        "direct_audio": ["aac", "mp3"],
        "max_width": 1920,
        "maxh": 720,
        "darr_norm": {"vh": 540, "vb": "2200k", "vmr": "2600k", "ab": "160k"},
    },
    # grupo de pantallas: no reproduce por sí mismo, hace de abanico hacia
    # sus miembros (cada uno resuelve con SU perfil)
    "group": {
        "label": "Grupo",
        "direct_video": [],
        "direct_audio": [],
        "max_width": 0,
        "maxh": 720,
        "darr_norm": {"vh": 540, "ab": "160k"},
    },
}

# El Show del despacho: acciones ESPHome + sensores de estado (docs/ha-integration.md)
BUILTIN_PLAYERS = [
    {
        "name": "Despacho",
        "kind": "techo5",
        "config": {
            "play_service": "esphome.despacho_play_video",
            "stop_service": "esphome.despacho_stop_video",
            "pause_service": "esphome.despacho_pause_video",
            "resume_service": "esphome.despacho_resume_video",
            # el master media_player del Show acepta volume_set (afecta al
            # altavoz), pero no reporta su propio nivel: para pintar el % en
            # la UI leemos del entity del speaker
            "volume_entity": "media_player.despacho_despacho",
            "volume_state": "media_player.despacho_despacho_speaker",
            "state_sensor": "sensor.despacho_despacho_video_state",
            "title_sensor": "sensor.despacho_despacho_video_title",
            "error_sensor": "sensor.despacho_despacho_video_error",
        },
    },
    # la pestaña del usuario: play() devuelve la URL y reproduce la SPA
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
    return out


def can_direct_play(p: Player, media: dict) -> bool:
    """¿El reproductor traga este Media tal cual? (decisión a lo script HA)"""
    prof = profile_of(p)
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
