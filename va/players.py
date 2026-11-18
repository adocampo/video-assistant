"""Perfiles de reproductor y registro de los_builtin.

El perfil describe qué puede reproducir el trasto **sin pasar por el proxy**:
codecs directos, ancho máximo… Si algo no encaja (o se piden audio/subs
concretos), la URL que se le manda ya viene de /transcode.
"""
from sqlmodel import Session, select

from .db import Player

# codecs que el Show (ESPHome/TECHO5) digiere directamente — mismas listas
# que el Jinja de script.plex_a_despacho
PROFILES: dict[str, dict] = {
    "techo5": {
        "label": "TECHO5 Show",
        "direct_video": ["h264", "msmpeg4v3", "mpeg4", "mpeg2video"],
        "direct_audio": ["aac", "mp3", "ac3", "eac3"],
        "max_width": 1920,
        "maxh": 720,          # el proxy escala a esta altura si hace falta
    },
    "generic": {
        "label": "Genérico",
        "direct_video": [],   # todo por proxy
        "direct_audio": [],
        "max_width": 0,
        "maxh": 720,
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
    si lo tenemos desincronizado de PROFILES por si acaso)."""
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
        elif exists.profile_json != prof:
            exists.profile_json = prof
            db.add(exists)
    db.commit()


def profile_of(p: Player) -> dict:
    import json
    return json.loads(p.profile_json or "{}") or PROFILES.get(p.kind, PROFILES["generic"])


def config_of(p: Player) -> dict:
    import json
    return json.loads(p.config_json or "{}")


def can_direct_play(p: Player, media: dict) -> bool:
    """¿El reproductor traga este Media tal cual? (decisión a lo script HA)"""
    prof = profile_of(p)
    return (media.get("videoCodec") in prof["direct_video"]
            and media.get("audioCodec") in prof["direct_audio"]
            and (media.get("width") or 0) <= (prof["max_width"] or 0))


def player_json(p: Player) -> dict:
    return {"id": p.id, "name": p.name, "kind": p.kind,
            "builtin": p.builtin, "profile": profile_of(p).get("label", p.kind)}
