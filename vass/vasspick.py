"""Touch picker (techo5-vass add-on) for TECHO5 Shows.

The door is always the generic action `esphome.<slug>_addon_command` with
`{addon: "techo5-vass", command: ..., args: <JSON string>}` — the dedicated
actions of the core design (`<slug>_show_pick`, `<slug>_set_vass_config`)
died with the PR the maintainer closed when the picker became an add-on.

- `show_pick`: unfolds the touch list on the device (voice flow: if the
  add-on is missing or fails, the failure is swallowed and voice keeps
  reading the list).
- `provision`: auto-provisioning — pushes {url, token, player_id} with
  `command: "set_config"`. If the add-on doesn't implement it yet, the
  failure is swallowed and retried once per hour; the manual config in the
  add-on's setup remains the fallback.

The token is per device (revocable from Settings → API tokens as
`picker:<name>`) and lives in clear in config_json, just like the Plex
tokens already stored there: same threat model (LAN).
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

_RETRY = 3600.0     # retry a failed attempt once per hour


def _owner(db: Session) -> User | None:
    return (db.exec(select(User).where(User.role == "admin")).first()
            or db.exec(select(User)).first())


def _device_token(db: Session, p: Player) -> str:
    """The device's API token: settled once and stored in its config."""
    cfg = json.loads(p.config_json or "{}")
    if t := cfg.get("vass_token"):
        return t
    user = _owner(db)
    if not user:
        raise RuntimeError("no owner user for the picker token")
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
    """The ESPHome slug of the Show if it is one (panel_play_video → panel)."""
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
    """Slugs of Shows whose `addon_command` HA publishes right now: the door
    of the techo5-vass add-on. The _slug() pattern is not enough — the
    official Portal (Panel) has play_video but runs no add-ons, and without
    this filter vass would push set_config to it every hour forever. None if
    HA doesn't respond: we don't filter blind (provision already swallows
    the failure)."""
    try:
        svcs = await ha.get_services(ha.ha_url(), ha.ha_token())
    except ha.HAError:
        return None
    return {s[:-len("_addon_command")] for s in svcs.get("esphome", {})
            if s.endswith("_addon_command")}


async def provision_needing(db: Session) -> None:
    """Callable from the discovery loop: brings lagging Shows up to date.
    Silent if there is nothing to do."""
    needing = [p for p in db.exec(select(Player)).all() if _slug(p) and _needs(p)]
    if not needing:
        return
    doors = await _addon_doors()
    for p in needing:
        if doors is not None and _slug(p) not in doors:
            continue        # device without add-on system: no door
        await provision(db, p)


async def provision(db: Session, p: Player) -> bool:
    """Pushes {url, token, player_id} to the Show. True if the device accepted it."""
    slug = _slug(p)
    if not slug:
        return False
    if not config.PUBLIC_URL:
        # without a public URL the device has no way to see us (the request
        # host would be HA's). Set VASS_PUBLIC_URL.
        log.warning("picker: VASS_PUBLIC_URL missing; %s cannot be auto-provisioned",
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
        # add-on without set_config (or Show off): not news every 2 min
        log.debug("picker: %s did not accept the config (%s)", p.name, e)
        _mark(db, p, {"vass_pick_try": time.time()})
        return False
    _mark(db, p, {"vass_pick_try": time.time(), "vass_pick_ok": True})
    log.info("picker auto-provisioned: %s (player %s)", p.name, p.id)
    return True


async def show_pick(p: Player, query: str) -> bool:
    """Unfolds the touch results list on the Show.

    Called from the voice flow when a search yields several candidates: if
    the device lacks the add-on, the service doesn't exist or blows up, the
    failure is swallowed and it returns False — voice keeps reading the list
    through the speaker, just like play_media retries.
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
        log.debug("picker: %s did not accept the pick (%s)", p.name, e)
        return False


def _mark(db: Session, p: Player, patch: dict) -> None:
    """Patches config_json by re-reading it: _device_token may have written
    meanwhile (the settled token lives there)."""
    cfg = json.loads(p.config_json or "{}")
    cfg.update(patch)
    p.config_json = json.dumps(cfg)
    db.add(p)
    db.commit()
