"""Descubrimiento automático de reproductores desde Home Assistant.

A la manera de Music Assistant: los aparatos que HA ve, VASS los añade solo,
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

from . import ha, vasspick
from .db import KV, Player, engine

log = logging.getLogger("vass.hadiscover")

_INTERVAL = 120          # s entre barridos
_DISMISS_KEY = "ha:dismissed"
_TAKEN = object()        # marcador: un nombre ya asignado en este barrido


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


def _owns(local: str, slug: str, suffix: str = "") -> bool:
    """¿El id local de la entidad pertenece al slug? Con el aparato emparejado
    bajo una área, ESPHome prefija las ENTIDADES (sensor.despacho_techo5_panel
    _9e2eea_video_state) pero no los SERVICIOS (techo5_panel_9e2eea_play_
    video): el slug puede llegar prefijado y el mero startswith se queda corto
    (y un prefijo suelto tipo «panel» sobre «panelera» tampoco vale: por eso
    el delimitador). `suffix` es la parte final que ya sabemos del id: debe
    estar de verdad, no se recorta a ciegas (si no, cualquier entidad larga
    del mismo aparato se disfraza de sensor de vídeo)."""
    if suffix:
        if not local.endswith(suffix):
            return False
        local = local[:-len(suffix)]
    return local == slug or local.endswith(f"_{slug}")


_DISC_KEYS = ("play_service", "stop_service", "pause_service", "resume_service",
              "volume_entity", "volume_state", "state_sensor", "title_sensor",
              "error_sensor", "portal")


def _shows(services: dict, states: list, ent_dev: dict | None = None,
           dev_name: dict | None = None) -> list[dict]:
    """Shows TECHO5: servicios esphome `*_play_video` sin reproductor aún."""
    es = services.get("esphome", {})
    have = {s for s in es if s.endswith("_play_video")}
    out = []
    for svc in sorted(have):
        slug = svc[: -len("_play_video")]
        spec = {"play_service": f"esphome.{slug}_play_video"}
        if slug.startswith("techo5_panel"):
            # Portal oficial: un Android, no un Show con firmware techo5. Come
            # HLS nativo y no digiere el fMP4 del remux (ver serve_plugin_mp4)
            spec["portal"] = True
        for act in ("stop", "pause", "resume"):
            s = f"{slug}_{act}_video"      # las claves vienen sin prefijo de dominio
            if s in es:
                spec[f"{act}_service"] = f"esphome.{s}"
        # el media_player master del Show (el más corto del slug: los
        # sub-entidades llevan sufijos _speaker, _2…; el slug puede venir
        # prefijado por el área, ver _owns)
        cands = [s["entity_id"] for s in states
                 if s["entity_id"].startswith("media_player.")
                 and _owns(s["entity_id"].split(".", 1)[1], slug)
                 and not s["entity_id"].endswith("_speaker")]
        if cands:
            spec["volume_entity"] = sorted(cands, key=len)[0]
        # el nivel de volumen se lee del speaker (el master no lo reporta)
        spk = [s["entity_id"] for s in states
               if s["entity_id"].startswith("media_player.")
               and _owns(s["entity_id"].split(".", 1)[1], slug, "_speaker")]
        if spk:
            spec["volume_state"] = sorted(spk, key=len)[0]
        # los sensores de vídeo llevan el nombre del dispositivo, no siempre
        # el slug pelado (p. ej. salón → sensor.salon_salon_video_state, y con
        # área: sensor.despacho_techo5_panel_9e2eea_video_state)
        for k, suf in (("state_sensor", "video_state"),
                       ("title_sensor", "video_title"),
                       ("error_sensor", "video_error")):
            ent = next((s["entity_id"] for s in states
                        if s["entity_id"].startswith("sensor.")
                        and _owns(s["entity_id"].split(".", 1)[1], slug, f"_{suf}")), "")
            if ent:
                spec[k] = ent
        # nombre: primero el del dispositivo del registro — es lo que el
        # usuario edita al renombrar, y las entidades viejas no siguen el
        # cambio; si no, el friendly del master; si no, el del sensor de
        # estado recortando « Video state»; y si no, el slug, que al menos
        # es único
        name = ""
        for ent in (spec.get("volume_entity"), spec.get("state_sensor")):
            name = (dev_name or {}).get((ent_dev or {}).get(ent or "", ""), "")
            if name:
                break
        if not name:
            for ent, cut in ((spec.get("volume_entity"), ""),
                             (spec.get("state_sensor"), " video state")):
                if not ent:
                    continue
                name = next((s["attributes"].get("friendly_name", "")
                             for s in states if s["entity_id"] == ent), "")
                if name and cut and name.lower().endswith(cut):
                    name = name[: -len(cut)].strip()
                if name:
                    break
        name = name or slug
        out.append({"name": name, "kind": "techo5", "config": spec,
                    "device": (ent_dev or {}).get(spec.get("volume_entity")
                                                  or spec.get("state_sensor") or "")})
    return out


def _media_players(states: list, show_slugs: tuple[str, ...] = (),
                   ent_dev: dict | None = None,
                   ent_platform: dict | None = None) -> list[dict]:
    """media_player disponibles, uno por nombre (gana el de más capacidades:
    el master gana a las sub-entidades assistant/speaker). No filtramos por
    el flag play_media: HA moderno reporta features poco de fiar y si un
    aparato no traga la URL, el error llega al reproducir y el usuario lo
    borra (y dismiss lo recuerda). Las entidades de un Show ya descubierto
    (media_player.<slug>…) se saltan: serían duplicados del techo5. Las del
    propio custom component de VASS también: son la foto en HA de un player
    que ya existe aquí — redescubrirlas sería un bucle (entidad → player →
    entidad…)."""
    best: dict[str, tuple[int, dict]] = {}
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("media_player.") or s.get("state") == "unavailable":
            continue
        if (ent_platform or {}).get(eid) == "video_assistant":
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
                        "volume_entity": s["entity_id"]},
             "device": (ent_dev or {}).get(s["entity_id"], "")}
            for name, (_, s) in best.items()]


async def discover(db: Session) -> int:
    """Un barrido: devuelve cuántos reproductores nuevos se crearon (las
    mejoras ha→techo5 cuentan también). Refresca además los nombres que HA
    cambió: el player sigue el renombrado salvo que el usuario lo hubiera
    personalizado en VASS (name ≠ ha_name registrado → intocable)."""
    if not (ha.ha_url() and ha.ha_token()):
        return 0
    states = await ha.get_states(ha.ha_url(), ha.ha_token())
    services = await ha.get_services(ha.ha_url(), ha.ha_token())
    try:    # los registros casan candidatos con players por dispositivo:
            # renombrar en HA no cambia el device_id y evita duplicados
        registry = await ha.get_entity_registry(ha.ha_url(), ha.ha_token())
        ent_dev = {e["entity_id"]: e.get("device_id")
                   for e in registry if e.get("device_id")}
        ent_platform = {e["entity_id"]: (e.get("platform") or "")
                        for e in registry if e.get("entity_id")}
        dev_name = {d["id"]: (d.get("name_by_user") or d.get("name") or "")
                    for d in await ha.get_device_registry(ha.ha_url(), ha.ha_token())}
    except ha.HAError:
        ent_dev, dev_name, ent_platform = {}, {}, {}
    used_ents, _ = _referenced(db)
    dismissed = set(json.loads(_kv(db, _DISMISS_KEY, "[]")))
    players = db.exec(select(Player)).all()
    by_name: dict = {}
    for p in players:
        by_name.setdefault(p.name.strip().lower(), p)
    by_key: dict[str, Player] = {}
    by_dev: dict[str, Player] = {}
    by_token: dict[str, Player] = {}     # tokens del entity_id → player «ha»
    for p in players:
        cfg = json.loads(p.config_json or "{}")
        key = cfg.get("media_player_entity") or cfg.get("play_service") or ""
        if key:
            by_key[key] = p
        if p.kind == "ha" and cfg.get("media_player_entity"):
            for tok in cfg["media_player_entity"].split(".", 1)[-1].split("_"):
                by_token.setdefault(tok, p)
        for ent in (cfg.get("media_player_entity"), cfg.get("volume_entity"),
                    cfg.get("state_sensor")):
            d = ent_dev.get(ent or "")
            if d and d not in by_dev:
                by_dev[d] = p
    added = 0
    dirty = False
    from .players import PROFILES
    shows = _shows(services, states, ent_dev, dev_name)
    # un Show descubierto ya se lleva su media_player (el MA o el dlna_dmr son
    # la misma caja por otra puerta: duplicado)
    slugs = tuple(s["config"]["play_service"].split(".")[1][:-len("_play_video")]
                  for s in shows if s["config"].get("play_service"))
    for cand in shows + _media_players(states, slugs, ent_dev, ent_platform):
        cfg_c = cand["config"]
        key = cfg_c.get("media_player_entity") or cfg_c.get("play_service", "")
        if key in dismissed:
            continue
        old = by_key.get(key)
        if old is None and cand.get("device"):
            old = by_dev.get(cand["device"])
        if old is None:
            old = by_name.get(cand["name"].strip().lower())
        if (old is None and cand["kind"] == "techo5"
                and cfg_c.get("play_service")):
            # red de seguridad del renombrado (plan, problema 2a): un aparato
            # renombrado cambia de slug (panel_play_video) pero su media_player
            # viejo conserva el entity_id antiguo (techo5_panel_540a85), y los
            # dispositivos MA y esphome son registros aparte: ni clave ni
            # dispositivo casan. El token del slug sí sobrevive en el id.
            slug = key.split(".")[1][:-len("_play_video")]
            old = by_token.get(slug)
        if old is None:
            if key in used_ents:
                continue
            db.add(Player(name=cand["name"], kind=cand["kind"],
                          profile_json=json.dumps(PROFILES[cand["kind"]]),
                          config_json=json.dumps({**cfg_c, "ha_name": cand["name"]})))
            by_name[cand["name"].strip().lower()] = _TAKEN   # no doblar en el barrido
            added += 1
            dirty = True
            log.info("descubierto reproductor: %s (%s)", cand["name"], cand["kind"])
            continue
        if old is _TAKEN or old.builtin:
            continue
        cfg = json.loads(old.config_json or "{}")
        changed = False
        if (old.kind == "ha" and cand["kind"] == "techo5"
                and cfg_c.get("play_service") and cfg_c.get("state_sensor")):
            # el aparato empezó a exponer play_video (vídeo activado en un
            # Show, o el firmware nuevo del Panel): subir el descubierto a
            # techo5 in situ, conservando los overrides del usuario. Solo con
            # acciones Y sensores listos: a medias dejaría el seguimiento de
            # sesión ciego; el siguiente barrido (≤2 min) lo completa.
            cfg.update(cfg_c)
            old.kind = "techo5"
            old.profile_json = json.dumps(PROFILES["techo5"])
            changed = True
            added += 1
            log.info("reproductor mejorado a Show TECHO5: %s", old.name)
        ha_name = cfg.get("ha_name") or old.name   # legado: el nombre actual
        if old.kind == "techo5" and cand["kind"] == "techo5":
            # re-emparejar cambia los servicios y los entity_ids (y el prefijo
            # de área con ellos): lo descubierto se reconstruye en cada barrido
            # — nunca se parchea a mano. Lo que el aparato no sabe (tokens,
            # provisión, preferencias) se queda donde está.
            for k in _DISC_KEYS:
                if k in cfg_c:
                    if cfg.get(k) != cfg_c[k]:
                        cfg[k] = cfg_c[k]
                        changed = True
                elif cfg.get(k):
                    del cfg[k]
                    changed = True
        if cand["name"] != old.name and old.name == ha_name:
            log.info("renombrado desde HA: %s → %s", old.name, cand["name"])
            old.name = cand["name"]
            changed = True
        if "ha_name" not in cfg:      # players anteriores al refresco: a partir
            cfg["ha_name"] = old.name  # de ahora sabemos si el nombre es de HA
            changed = True
        if changed:
            cfg["ha_name"] = cand["name"]
            old.config_json = json.dumps(cfg)
            db.add(old)
            by_name[cand["name"].strip().lower()] = old
            dirty = True
    if dirty:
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
                await vasspick.provision_needing(db)
        except Exception as e:      # noqa: BLE001 — HA caído no es noticia cada 2 min
            log.debug("descubrimiento HA: %s", e)
        await asyncio.sleep(_INTERVAL)
