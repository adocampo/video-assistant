"""Automatic player discovery from Home Assistant.

In the Music Assistant manner: whatever HA sees, VASS adds by itself, no
forms. Two families:

- **TECHO5 Shows**: any ESPHome device exposing the `<slug>_play_video`
  service (the TECHO5 firmware) comes in as kind `techo5` with its
  play/stop/pause actions and its sensors if they exist.
- **generic media_player**: any available `media_player` that supports
  play_media comes in as kind `ha`: the URL is sent via
  `media_player.play_media` (Plex clients, TVs, screen speakers…).

If the user deletes a discovered one, it's remembered in KV (`ha:dismissed`)
so it doesn't come back to life on the next sweep. Names and entities already
used by existing players are never duplicated.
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

_INTERVAL = 120          # s between sweeps
_DISMISS_KEY = "ha:dismissed"
AUDIO_ONLY_KEY = "ha:audio_only"  # the user's answer: "" (not asked) | show | hide
# media_player platforms that can't be handed a video URL: Music Assistant
# plays music, the Android TV remote only takes apps, links and channels
_REMOTE_ONLY = "androidtv_remote"
_NO_VIDEO = ("music_assistant", _REMOTE_ONLY)
_TAKEN = object()        # marker: a name already assigned in this sweep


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
    """The user deleted a discovered player: note its identifiers so the
    sweep doesn't bring it back."""
    cfg = json.loads(p.config_json or "{}")
    keys = [k for k in ("media_player_entity", "play_service") if cfg.get(k)]
    if not keys:
        return
    dismissed = json.loads(_kv(db, _DISMISS_KEY, "[]"))
    dismissed += [cfg[k] for k in keys]
    _kv_set(db, _DISMISS_KEY, json.dumps(sorted(set(dismissed))))


def _audio_only_players(db: Session) -> list[tuple[Player, dict]]:
    rows = [(p, json.loads(p.config_json or "{}"))
            for p in db.exec(select(Player)).all()]
    return [(p, cfg) for p, cfg in rows if cfg.get("audio_only")]


def audio_only_state(db: Session) -> dict:
    """What the UI needs to ask «add the audio-only devices too?»."""
    choice = _kv(db, AUDIO_ONLY_KEY)
    count = len(_audio_only_players(db))
    return {"ask": not choice and count > 0, "count": count,
            "show": choice == "show"}


def set_audio_only(db: Session, show: bool) -> None:
    """Apply the answer to the known audio-only devices; later discoveries
    follow it."""
    for p, cfg in _audio_only_players(db):
        cfg["hidden"] = not show
        p.config_json = json.dumps(cfg)
        db.add(p)
    _kv_set(db, AUDIO_ONLY_KEY, "show" if show else "hide")


def _referenced(db: Session) -> tuple[set[str], set[str]]:
    """(entities/services already used, names in use) of the current players."""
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
    """Does the entity's local id belong to the slug? With the device paired
    under an area, ESPHome prefixes the ENTITIES (sensor.despacho_techo5_panel
    _9e2eea_video_state) but not the SERVICES (techo5_panel_9e2eea_play_
    video): the slug may arrive prefixed and a bare startswith falls short
    (and a loose prefix like «panel» over «panelera» doesn't count either:
    hence the delimiter). `suffix` is the trailing part we already know of the
    id: it must really be there, it's not trimmed blindly (otherwise any long
    entity of the same device would disguise itself as a video sensor)."""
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
    """TECHO5 Shows: esphome `*_play_video` services without a player yet."""
    es = services.get("esphome", {})
    have = {s for s in es if s.endswith("_play_video")}
    out = []
    for svc in sorted(have):
        slug = svc[: -len("_play_video")]
        spec = {"play_service": f"esphome.{slug}_play_video"}
        if slug.startswith("techo5_panel"):
            # Official Portal: an Android, not a Show with techo5 firmware. It
            # eats native HLS and doesn't digest the remux fMP4 (see serve_plugin_mp4)
            spec["portal"] = True
        for act in ("stop", "pause", "resume"):
            s = f"{slug}_{act}_video"      # keys come without domain prefix
            if s in es:
                spec[f"{act}_service"] = f"esphome.{s}"
        # the Show's master media_player (the shortest one for the slug: the
        # sub-entities carry _speaker, _2… suffixes; the slug may be prefixed
        # by the area, see _owns)
        cands = [s["entity_id"] for s in states
                 if s["entity_id"].startswith("media_player.")
                 and _owns(s["entity_id"].split(".", 1)[1], slug)
                 and not s["entity_id"].endswith("_speaker")]
        if cands:
            spec["volume_entity"] = sorted(cands, key=len)[0]
        # the volume level is read from the speaker (the master doesn't report it)
        spk = [s["entity_id"] for s in states
               if s["entity_id"].startswith("media_player.")
               and _owns(s["entity_id"].split(".", 1)[1], slug, "_speaker")]
        if spk:
            spec["volume_state"] = sorted(spk, key=len)[0]
        # the video sensors carry the device name, not always the bare
        # slug (e.g. salón → sensor.salon_salon_video_state, and with
        # area: sensor.despacho_techo5_panel_9e2eea_video_state)
        for k, suf in (("state_sensor", "video_state"),
                       ("title_sensor", "video_title"),
                       ("error_sensor", "video_error")):
            ent = next((s["entity_id"] for s in states
                        if s["entity_id"].startswith("sensor.")
                        and _owns(s["entity_id"].split(".", 1)[1], slug, f"_{suf}")), "")
            if ent:
                spec[k] = ent
        # name: first the one from the registry device — that's what the user
        # edits when renaming, and old entities don't follow the change; if
        # not, the master's friendly name; if not, the state sensor's minus
        # « Video state»; and if not, the slug, which at least is unique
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


def _audio_only(states: list, ent_platform: dict | None = None) -> set[str]:
    """Names whose every declared device_class is «speaker». One screen often
    shows up through several integrations and only some say «tv», so a single
    non-speaker class under the same name keeps it visible. No class at all
    means unknown: visible too."""
    classes: dict[str, set[str]] = {}
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("media_player.") \
                or (ent_platform or {}).get(eid) == "video_assistant":
            continue
        a = s.get("attributes") or {}
        if cls := a.get("device_class"):
            name = (a.get("friendly_name") or eid).strip()
            classes.setdefault(name, set()).add(cls)
    return {name for name, seen in classes.items() if seen == {"speaker"}}


def _media_players(states: list, show_slugs: tuple[str, ...] = (),
                   ent_dev: dict | None = None,
                   ent_platform: dict | None = None) -> list[dict]:
    """Available media_players, one per name (the most capable wins: the
    master beats the assistant/speaker sub-entities). We don't filter by the
    play_media flag: modern HA reports features unreliably and if a device
    doesn't swallow the URL, the error arrives at play time and the user
    deletes it (and dismiss remembers it). Entities of an already discovered
    Show (media_player.<slug>…) are skipped: they'd be duplicates of the
    techo5. Those of VASS's own custom component too: they're the photo in HA
    of a player that already exists here — rediscovering them would be a loop
    (entity → player → entity…)."""
    platforms = ent_platform or {}
    # names that some entity can really play video on, available or not: a
    # Music Assistant twin must never stand in for it
    video = {((s.get("attributes") or {}).get("friendly_name")
              or s.get("entity_id", "")).strip()
             for s in states
             if platforms.get(s.get("entity_id", ""), "") not in
             (*_NO_VIDEO, "video_assistant")}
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
        if name.lower().endswith(" speaker"):   # audio sub-entity, not a screen
            continue
        # Plex clients: they're a mirror of other people's sessions (another
        # user is watching something on their FireTV) and HA can't stop them
        # if it didn't launch them — they only confuse («why is this playing?»).
        # Not discovered.
        if eid.startswith("media_player.plex") or name.startswith("Plex ("):
            continue
        platform = platforms.get(eid, "")
        if platform == _REMOTE_ONLY or (platform in _NO_VIDEO and name in video):
            continue
        feats = a.get("supported_features") or 0
        if name not in best or feats > best[name][0]:
            best[name] = (feats, s)
    audio = _audio_only(states, ent_platform)
    return [{"name": name, "kind": "ha", "audio_only": name in audio,
             "config": {"media_player_entity": s["entity_id"],
                        "volume_entity": s["entity_id"]},
             "device": (ent_dev or {}).get(s["entity_id"], ""),
             "cast": platforms.get(s["entity_id"]) == "cast"}
            for name, (_, s) in best.items()]


async def discover(db: Session) -> int:
    """One sweep: returns how many new players were created (ha→techo5
    upgrades count too). It also refreshes the names HA changed: the player
    follows the rename unless the user had personalized it in VASS
    (name ≠ registered ha_name → untouchable)."""
    if not (ha.ha_url() and ha.ha_token()):
        return 0
    states = await ha.get_states(ha.ha_url(), ha.ha_token())
    services = await ha.get_services(ha.ha_url(), ha.ha_token())
    try:    # the registries match candidates with players by device:
            # renaming in HA doesn't change the device_id and avoids duplicates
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
    by_token: dict[str, Player] = {}     # entity_id tokens → «ha» players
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
    hide_audio = _kv(db, AUDIO_ONLY_KEY) != "show"
    from .players import PROFILES
    shows = _shows(services, states, ent_dev, dev_name)
    # a discovered Show already brings its media_player (the MA or the dlna_dmr
    # are the same box through another door: duplicate)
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
            # rename safety net (plan, problem 2a): a renamed device changes
            # slug (panel_play_video) but its old media_player keeps the old
            # entity_id (techo5_panel_540a85), and MA and esphome devices are
            # separate registries: neither key nor device matches. The slug
            # token does survive in the id.
            slug = key.split(".")[1][:-len("_play_video")]
            old = by_token.get(slug)
        if old is None:
            if key in used_ents:
                continue
            new_cfg = {**cfg_c, "ha_name": cand["name"]}
            if cand.get("cast"):
                new_cfg["cast"] = True
            if cand.get("audio_only"):
                new_cfg.update(audio_only=True, hidden=hide_audio)
            db.add(Player(name=cand["name"], kind=cand["kind"],
                          profile_json=json.dumps(PROFILES[cand["kind"]]),
                          config_json=json.dumps(new_cfg)))
            by_name[cand["name"].strip().lower()] = _TAKEN   # don't double up in the sweep
            added += 1
            dirty = True
            log.info("discovered player: %s (%s)", cand["name"], cand["kind"])
            continue
        if old is _TAKEN or old.builtin:
            continue
        cfg = json.loads(old.config_json or "{}")
        changed = False
        if (old.kind == "ha" and cand["kind"] == "techo5"
                and cfg_c.get("play_service") and cfg_c.get("state_sensor")):
            # the device started exposing play_video (video enabled on a
            # Show, or the Panel's new firmware): upgrade the discovery to
            # techo5 in situ, keeping the user's overrides. Only with actions
            # AND sensors ready: half-done would leave session tracking blind;
            # the next sweep (≤2 min) completes it.
            cfg.update(cfg_c)
            cfg.pop("hidden", None)     # it has a screen after all
            cfg.pop("audio_only", None)
            old.kind = "techo5"
            old.profile_json = json.dumps(PROFILES["techo5"])
            changed = True
            added += 1
            log.info("player upgraded to TECHO5 Show: %s", old.name)
        # players discovered before the flag existed get the default once;
        # whatever is stored afterwards is the user's choice
        if old.kind == "ha" and cand.get("audio_only") and not cfg.get("audio_only"):
            cfg["audio_only"] = True
            cfg.setdefault("hidden", hide_audio)
            changed = True
        if old.kind == "ha" and cand["kind"] == "ha" and ent_platform:
            current = cfg.get("media_player_entity", "")
            new = cfg_c["media_player_entity"]
            # registered before video-capable entities were preferred
            if current != new and ent_platform.get(current) in _NO_VIDEO \
                    and ent_platform.get(new) not in _NO_VIDEO:
                log.info("%s: %s can't play video, using %s", old.name,
                         current, new)
                cfg.update(cfg_c)
                current, changed = new, True
            if current == new and bool(cfg.get("cast")) != cand["cast"]:
                cfg["cast"] = cand["cast"]
                changed = True
        ha_name = cfg.get("ha_name") or old.name   # legacy: the current name
        if old.kind == "techo5" and cand["kind"] == "techo5":
            # re-pairing changes the services and the entity_ids (and the area
            # prefix with them): the discovery is rebuilt on every sweep —
            # never patched by hand. What the device doesn't know (tokens,
            # provisioning, preferences) stays where it is.
            for k in _DISC_KEYS:
                if k in cfg_c:
                    if cfg.get(k) != cfg_c[k]:
                        cfg[k] = cfg_c[k]
                        changed = True
                elif cfg.get(k):
                    del cfg[k]
                    changed = True
        if cand["name"] != old.name and old.name == ha_name:
            log.info("renamed from HA: %s → %s", old.name, cand["name"])
            old.name = cand["name"]
            changed = True
        if "ha_name" not in cfg:      # players from before the refresh: from
            cfg["ha_name"] = old.name  # now on we know if the name is HA's
            changed = True
        if changed:
            cfg["ha_name"] = cand["name"]
            old.config_json = json.dumps(cfg)
            db.add(old)
            by_name[cand["name"].strip().lower()] = old
            dirty = True
    # already registered remote-only entities: out of the pickers, once
    for p in players:
        cfg = json.loads(p.config_json or "{}")
        entity = cfg.get("media_player_entity", "")
        if ent_platform.get(entity) == _REMOTE_ONLY and "hidden" not in cfg:
            p.config_json = json.dumps({**cfg, "hidden": True})
            db.add(p)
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
    await asyncio.sleep(8)     # with HA and the builtins already up
    while True:
        try:
            with Session(engine) as db:
                await discover(db)
                await vasspick.provision_needing(db)
        except Exception as e:      # noqa: BLE001 — HA down is no news every 2 min
            log.debug("HA discovery: %s", e)
        await asyncio.sleep(_INTERVAL)
