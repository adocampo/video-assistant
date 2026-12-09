"""Picker táctil (add-on techo5-vass) para los Shows TECHO5.

La puerta es siempre la acción genérica `esphome.<slug>_addon_command` con
`{addon: "techo5-vass", command: ..., args: <string JSON>}` — las acciones
dedicadas del diseño de core (`<slug>_show_pick`, `<slug>_set_vass_config`)
murieron con el PR que el mantenedor cerró cuando el picker pasó a add-on.

- `show_pick`: despliega la lista táctil en el aparato (flujo de voz: si el
  add-on no está o falla, se traga el fallo y la voz sigue leyendo la lista).
- `provision`: auto-provisión — empuja {url, token, player_id} con
  `command: "set_config"`. Si el add-on aún no lo implementa, el fallo se
  traga y se reintenta una vez por hora; la config manual del setup del
  add-on sigue siendo el fallback.

El token es por aparato (revocable desde Ajustes → API tokens como
`picker:<nombre>`) y vive en claro en config_json, igual que los tokens de
Plex que ya guarda ahí: mismo modelo de amenaza (LAN).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time

from sqlmodel import Session, select

from . import config, ha
from .db import ApiToken, Player, User
from .players import PICK_ADDON

log = logging.getLogger(__name__)

_RETRY = 3600.0     # reintenta el intento fallido una vez por hora


def _owner(db: Session) -> User | None:
    return (db.exec(select(User).where(User.role == "admin")).first()
            or db.exec(select(User)).first())


def _device_token(db: Session, p: Player) -> str:
    """Token de API del aparato: se cuaja una vez y se guarda en su config."""
    cfg = json.loads(p.config_json or "{}")
    if t := cfg.get("vass_token"):
        return t
    user = _owner(db)
    if not user:
        raise RuntimeError("no hay usuario dueño para el token del picker")
    raw = "vat_" + secrets.token_urlsafe(40)
    db.add(ApiToken(user_id=user.id, name=f"picker:{p.name}",
                    token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                    prefix=raw[:12]))
    cfg["vass_token"] = raw
    p.config_json = json.dumps(cfg)
    db.add(p)
    db.commit()
    return raw


def _slug(p: Player) -> str | None:
    """El slug ESPHome del Show si lo es (panel_play_video → panel)."""
    ps = str(json.loads(p.config_json or "{}").get("play_service") or "")
    if p.kind == "techo5" and ps.startswith("esphome.") \
            and ps.endswith("_play_video"):
        return ps.split(".")[1][:-len("_play_video")]
    return None


def _needs(p: Player) -> bool:
    cfg = json.loads(p.config_json or "{}")
    if cfg.get("vass_pick_ok"):
        return False
    return time.time() - float(cfg.get("vass_pick_try") or 0) > _RETRY


async def _addon_doors() -> set[str] | None:
    """Slugs de Shows cuyo `addon_command` publica HA ahora mismo: la puerta
    del add-on techo5-vass. El patrón de _slug() no basta — el Portal oficial
    (Panel) tiene play_video pero no corre add-ons, y sin este filtro vass le
    empujaría set_config cada hora para siempre. None si HA no responde: no
    filtramos a ciegas (provision ya se traga el fallo)."""
    try:
        svcs = await ha.get_services(ha.ha_url(), ha.ha_token())
    except ha.HAError:
        return None
    return {s[:-len("_addon_command")] for s in svcs.get("esphome", {})
            if s.endswith("_addon_command")}


async def provision_needing(db: Session) -> None:
    """Llamable desde el bucle de descubrimiento: pone al día los Shows que
    falten. Silencioso si no hay nada que hacer."""
    needing = [p for p in db.exec(select(Player)).all() if _slug(p) and _needs(p)]
    if not needing:
        return
    doors = await _addon_doors()
    for p in needing:
        if doors is not None and _slug(p) not in doors:
            continue        # aparato sin sistema de add-ons: no hay puerta
        await provision(db, p)


async def provision(db: Session, p: Player) -> bool:
    """Empuja {url, token, player_id} al Show. True si el aparato lo aceptó."""
    slug = _slug(p)
    if not slug:
        return False
    if not config.PUBLIC_URL:
        # sin URL pública no hay forma de que el aparato nos vea (el host de
        # la request sería el de HA). Configurar VASS_PUBLIC_URL.
        log.warning("picker: falta VASS_PUBLIC_URL; %s no se puede auto-proveer",
                    p.name)
        _mark(db, p, {"vass_pick_try": time.time()})
        return False
    try:
        tok = _device_token(db, p)
    except RuntimeError as e:
        log.warning("picker: %s", e)
        return False
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(), "esphome",
                              f"{slug}_addon_command",
                              {"addon": PICK_ADDON, "command": "set_config",
                               "args": json.dumps({"url": config.PUBLIC_URL,
                                                   "token": tok,
                                                   "player_id": p.id})})
    except ha.HAError as e:
        # add-on sin set_config (o Show apagado): no es noticia cada 2 min
        log.debug("picker: %s no aceptó la config (%s)", p.name, e)
        _mark(db, p, {"vass_pick_try": time.time()})
        return False
    _mark(db, p, {"vass_pick_try": time.time(), "vass_pick_ok": True})
    log.info("picker auto-proveído: %s (player %s)", p.name, p.id)
    return True


async def show_pick(p: Player, query: str) -> bool:
    """Despliega la lista táctil de resultados en el Show.

    Llamada desde el flujo de voz cuando una búsqueda da varios candidatos:
    si el aparato no tiene el add-on, el servicio no existe o revienta, se
    traga el fallo y devuelve False — la voz sigue leyendo la lista por
    altavoz, igual que los reintentos de play_media.
    """
    slug = _slug(p)
    if not slug:
        return False
    try:
        await ha.call_service(ha.ha_url(), ha.ha_token(), "esphome",
                              f"{slug}_addon_command",
                              {"addon": PICK_ADDON, "command": "pick",
                               "args": json.dumps({"query": query})})
        return True
    except ha.HAError as e:
        log.debug("picker: %s no aceptó el pick (%s)", p.name, e)
        return False


def _mark(db: Session, p: Player, patch: dict) -> None:
    """Parchea config_json releyéndolo: _device_token puede haber escrito
    mientras (el token cuajado vive ahí)."""
    cfg = json.loads(p.config_json or "{}")
    cfg.update(patch)
    p.config_json = json.dumps(cfg)
    db.add(p)
    db.commit()
