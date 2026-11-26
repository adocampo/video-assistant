"""Descubrimiento automático de reproductores desde Home Assistant.

A la manera de Music Assistant: los aparatos que HA ve, VA los añade solo,
sin formularios. Dos familias:

- **Shows TECHO5**: cualquier dispositivo ESPHome que exponga el servicio
  `<slug>_play_video` (la firmware TECHO5) entra como kind `techo5` con
  sus acciones de play/stop/pausa y sus sensores si existen.
- **media_player genéricos**: cualquier `media_player` disponible que
  soporte play_media entra como kind `ha`: se le manda la URL con
  `media_player.play_media` (Plex clients, TVs, altavoces con pantalla…).

Si el usuario borra uno descubierto, se recuerda en KV (`ha:dismissed`)
para no resucitarlo en el siguiente barrido. Nombres y entidades ya en
uso por reproductores existentes nunca se duplican.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from sqlmodel import Session, select

from . import config, ha
from .db import KV, Player, engine

log = logging.getLogger("va.hadiscover")

_INTERVAL = 120          # s entre barridos
_DISMISS_KEY = "ha:dismissed"


def _kv(db: Session, key: str, default: str = "") -> str:
    row = db.get(KV, key)
    return row.value if row else default


def _kv_set(db: Session, key: str, value: str) -> None:
    row = db.get(KV, key)
    if row:
        row.value = value
    else:
        row = KV(key=key, value=value)
    db.add(row)
    db.commit()


def dismiss(db: Session, p: Player) -> None:
    """El usuario borró un reproductor descubierto: apuntar sus señas para
    que el barrido no lo traiga de vuelta."""
    cfg = json.loads(p.config_json or "{}")
    keys = [k for k in ("media_player_entity", "play_service") if cfg.get(k)]
    if not keys:
        return
    dismissed = json.loads(_kv(db, _DISMISS_KEY, "[]"))
    dismissed += [cfg[k] for k in keys]
    _kv_set(db, _DISMISS_KEY, json.dumps(sorted(set(dismissed))))


def _referenced(db: Session) -> tuple[set[str], set[str]]:
    """(entidades/servicios ya usados, nombres en uso) de los players actuales."""
    ents: set[str] = set()
    names: set[str] = set()
    for p in db.exec(select(Player)).all():
        names.add(p.name.strip().lower())
        cfg = json.loads(p.config_json or "{}")
        for k in ("media_player_entity", "play_service", "stop_service",
                  "volume_entity", "volume_state", "state_sensor",
                  "title_sensor", "error_sensor"):
            if cfg.get(k):
                ents.add(cfg[k])
    return ents, names


def _shows(services: dict, states: list) -> list[dict]:
    """Shows TECHO5: servicios esphome `*_play_video` sin reproductor aún."""
    es = services.get("esphome", {})
    have = {s for s in es if s.endswith("_play_video")}
    out = []
    for svc in sorted(have):
        slug = svc[: -len("_play_video")]
        spec = {"play_service": f"esphome.{slug}_play_video"}
        for act in ("stop", "pause", "resume"):
            s = f"{slug}_{act}_video"      # las claves vienen sin prefijo de dominio
            if s in es:
                spec[f"{act}_service"] = f"esphome.{s}"
        # el media_player master del Show (el más corto con el prefijo del
        # slug: los sub-entidades llevan sufijos _speaker, _2…)
        cands = [s["entity_id"] for s in states
                 if s["entity_id"].startswith(f"media_player.{slug}")
                 and not s["entity_id"].endswith("_speaker")]
        if cands:
            spec["volume_entity"] = sorted(cands, key=len)[0]
        # el nivel de volumen se lee del speaker (el master no lo reporta)
        spk = [s["entity_id"] for s in states
               if s["entity_id"].startswith(f"media_player.{slug}")
               and s["entity_id"].endswith("_speaker")]
        if spk:
            spec["volume_state"] = sorted(spk, key=len)[0]
        # los sensores de vídeo llevan el nombre del dispositivo, no siempre
        # el slug pelado (despacho → sensor.despacho_despacho_video_state)
        for k, suf in (("state_sensor", "video_state"),
                       ("title_sensor", "video_title"),
                       ("error_sensor", "video_error")):
            ent = next((s["entity_id"] for s in states
                        if s["entity_id"].startswith(f"sensor.{slug}")
                        and s["entity_id"].endswith(f"_{suf}")), "")
            if ent:
                spec[k] = ent
        name = next((s["attributes"].get("friendly_name", slug)
                     for s in states if s["entity_id"] == spec.get("volume_entity")),
                    slug)
        out.append({"name": name, "kind": "techo5", "config": spec})
    return out


def _media_players(states: list, show_slugs: tuple[str, ...] = ()) -> list[dict]:
    """media_player disponibles, uno por nombre (gana el de más capacidades:
    el master gana a las sub-entidades assistant/speaker). No filtramos por
    el flag play_media: HA moderno reporta features poco de fiar y si un
    aparato no traga la URL, el error llega al reproducir y el usuario lo
    borra (y dismiss lo recuerda). Las entidades de un Show ya descubierto
    (media_player.<slug>…) se saltan: serían duplicados del techo5."""
    best: dict[str, tuple[int, dict]] = {}
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("media_player.") or s.get("state") == "unavailable":
            continue
        if any(eid.startswith(f"media_player.{slug}") for slug in show_slugs):
            continue
        a = s.get("attributes") or {}
        name = (a.get("friendly_name") or eid).strip()
        if name.lower().endswith(" speaker"):   # sub-entidad de audio, no pantalla
            continue
        # clientes Plex: son un espejo de sesiones ajenas (otro usuario está
        # viendo algo en su FireTV) y HA no puede pararlas si no las lanzó él
        # — solo confunden ("¿por qué reproduce esto?"). No se descubren.
        if eid.startswith("media_player.plex") or name.startswith("Plex ("):
            continue
        feats = a.get("supported_features") or 0
        if name not in best or feats > best[name][0]:
            best[name] = (feats, s)
    return [{"name": name, "kind": "ha",
             "config": {"media_player_entity": s["entity_id"],
                        "volume_entity": s["entity_id"]}}
            for name, (_, s) in best.items()]


async def discover(db: Session) -> int:
    """Un barrido: devuelve cuántos reproductores nuevos se crearon (las
    mejoras ha→techo5 cuentan también)."""
    if not (config.HA_URL and config.HA_TOKEN):
        return 0
    states = await ha.get_states(config.HA_URL, config.HA_TOKEN)
    services = await ha.get_services(config.HA_URL, config.HA_TOKEN)
    used_ents, used_names = _referenced(db)
    dismissed = set(json.loads(_kv(db, _DISMISS_KEY, "[]")))
    by_name = {p.name.strip().lower(): p for p in db.exec(select(Player)).all()}
    added = 0
    from .players import PROFILES
    shows = _shows(services, states)
    # un Show descubierto ya se lleva su media_player (el MA o el dlna_dmr son
    # la misma caja por otra puerta: duplicado)
    slugs = tuple(s["config"]["play_service"].split(".")[1][:-len("_play_video")]
                  for s in shows if s["config"].get("play_service"))
    for cand in shows + _media_players(states, slugs):
        key = cand["config"].get("media_player_entity") \
            or cand["config"].get("play_service", "")
        if key in used_ents or key in dismissed:
            continue
        old = by_name.get(cand["name"].strip().lower())
        if old and old.kind == "ha" and cand["kind"] == "techo5":
            # el aparato empezó a exponer play_video (vídeo activado en un
            # Show, o el firmware nuevo del Panel): subir el descubierto a
            # techo5 in situ, conservando los overrides del usuario
            cfg = json.loads(old.config_json or "{}")
            cfg.update(cand["config"])
            old.kind = "techo5"
            old.profile_json = json.dumps(PROFILES["techo5"])
            old.config_json = json.dumps(cfg)
            db.add(old)
            added += 1
            log.info("reproductor mejorado a Show TECHO5: %s", old.name)
            continue
        if old or cand["name"].strip().lower() in used_names:
            continue
        db.add(Player(name=cand["name"], kind=cand["kind"],
                      profile_json=json.dumps(PROFILES[cand["kind"]]),
                      config_json=json.dumps(cand["config"])))
        used_names.add(cand["name"].strip().lower())
        added += 1
        log.info("descubierto reproductor: %s (%s)", cand["name"], cand["kind"])
    if added:
        db.commit()
    return added


_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _loop():
    await asyncio.sleep(8)     # con HA y los builtin ya en pie
    while True:
        try:
            with Session(engine) as db:
                await discover(db)
        except Exception as e:      # noqa: BLE001 — HA caído no es noticia cada 2 min
            log.debug("descubrimiento HA: %s", e)
        await asyncio.sleep(_INTERVAL)
