"""V3: webplayer availability — the snapshot, the matching, the freshness
machine and the routing decision (§V3.2, §V3.3 and §V3.5 of the coordination
doc).

Three pieces, kept side by side because they answer one question — «can this
destination take a Web Player order?» — at three moments:

1. **The matching.** The add-on's entity ids are born from the HA *device
   name*, not from the service slug: the Web Player of the «Despacho» Show
   lives at ``binary_sensor.despacho_despacho_web_player_showing`` while its
   command door is ``esphome.despacho_addon_command``. Pairing by slug alone
   is therefore unstable, so the sensors are matched with the very same
   area-prefix-aware rule discovery uses (``hadiscover._owns``). No room is
   ever hardcoded, and the Picker — which rides the *same* generic
   ``addon_command`` service — can never be mistaken for the Web Player: only
   the ``*_web_player_*`` sensors count.

2. **The snapshot.** ``GET /api/players`` must not fire one HA request per
   row. ``ensure_fresh()`` keeps ONE cached read of ``get_states`` +
   ``get_services`` with a TTL, refreshed outside the serialization;
   ``availability()`` derives each player's summary from that cache. If HA is
   down the previous snapshot stays and the reason rides on the destination —
   unaffected players keep working.

3. **The freshness machine.** It belongs to VA (§11.2 of the W contract): VA
   seals the check time (``checked_at``) when it reads, and a stale read is
   *unknown*, never a guess. The ``available`` binary_sensor carries the
   add-on's signals 1+2 (daemon connected + renderer socket alive); the
   Widevine EME proof (signal 3) lives only here, stamped with the hour it
   was seen. Only a key system that actually passed the EME test on that
   Echo is ever announced (``key_systems``).

``decide()`` is the pure encoding of the §V3.5 routing table — no DB, no HA,
no side effects — with its case-by-case tests in ``tests/test_webplayer_status.py``.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone

from . import config, ha
from .db import KV, kv_put, utcnow
from .hadiscover import _owns

log = logging.getLogger("vass.webplayer_status")

# How long one HA read is trusted before /api/players refreshes it. Short
# enough that an install/uninstall is noticed quickly, long enough that a
# page of players doesn't hammer HA.
SNAPSHOT_TTL_S = 30

# How long an EME proof stays valid. The test certifies the Echo's Widevine
# capability, which is stable; it only goes stale with age (a future re-check
# renews it). Generous on purpose — this is a certification, not a heartbeat.
EME_MAX_AGE_S = 90 * 24 * 3600

# The add-on's three binary sensors, by suffix under the device. W4 (§11.2):
# `showing`/`playing` have been there since 0.1.0, `available` since 0.2.0.
_WEB_SENSOR_SUFFIXES = ("showing", "playing", "available")

# KV key of a Show's EME proof: {"key_systems": [...], "checked_at": iso}.
_EME_KEY = "webplayer:eme:{}"


# --- the cached HA snapshot ---------------------------------------------------

_raw = {"states": None, "services": None, "refreshed_at": None,
        "ha_ok": False, "error": ""}
_lock = asyncio.Lock()


async def ensure_fresh() -> None:
    """Keep the cached HA snapshot fresh — one read for the whole
    /api/players response, never one per row (§V3.3). Never raises: with HA
    down the previous snapshot stays in place and ``availability`` reports the
    staleness instead of breaking the page."""
    async with _lock:
        now = utcnow()
        if (_raw["refreshed_at"] is not None
                and (now - _raw["refreshed_at"]).total_seconds() < SNAPSHOT_TTL_S):
            return
        if not (ha.ha_url() and ha.ha_token()):
            return                      # HA not configured: nothing to read
        try:
            states = await ha.get_states(ha.ha_url(), ha.ha_token())
            services = await ha.get_services(ha.ha_url(), ha.ha_token())
        except Exception as e:          # noqa: BLE001 — HA down is not fatal
            _raw["ha_ok"] = False
            _raw["error"] = str(e)
            log.warning("webplayer: HA snapshot refresh failed: %s", e)
            return
        _raw["states"] = states
        _raw["services"] = services
        _raw["refreshed_at"] = utcnow()
        _raw["ha_ok"] = True
        _raw["error"] = ""


def _checked_iso() -> str | None:
    ra = _raw["refreshed_at"]
    return ra.isoformat() if ra else None


def _is_stale(now: datetime) -> bool:
    """A read older than the TTL (and not renewed) is stale (§V3.2: a stale
    read is unknown)."""
    ra = _raw["refreshed_at"]
    return ra is None or (now - ra).total_seconds() > SNAPSHOT_TTL_S


# --- matching the add-on to the Show ----------------------------------------

def _config(p) -> dict:
    try:
        return json.loads(p.config_json or "{}") or {}
    except (TypeError, ValueError):
        return {}


def _slug(p) -> str | None:
    """The ESPHome slug of the Show, from its play_service (the same rule as
    vasspick._slug / webplayer.addon_door). None when there is no door to
    derive — a player that cannot be commanded anyway."""
    ps = str(_config(p).get("play_service") or "")
    if p.kind == "techo5" and ps.startswith("esphome.") \
            and ps.endswith("_play_video"):
        return ps.split(".")[1][:-len("_play_video")]
    return None


def _find_sensors(slug: str, states: list) -> dict:
    """The Web Player's binary sensors for the Show whose slug is `slug`.
    Returns {showing/playing/available: state}; a missing key means that
    sensor is not published (an add-on older than 0.2.0 has no `available`).
    Matching goes through hadiscover._owns so the area-prefixed device names
    (despacho_despacho_web_player_*) pair with the service slug, and a
    foreign device — or the Picker — can never be grabbed."""
    out: dict = {}
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("binary_sensor."):
            continue
        local = eid.split(".", 1)[1]
        for name in _WEB_SENSOR_SUFFIXES:
            if _owns(local, slug, f"_web_player_{name}"):
                out[name] = s
    return out


async def showing(p) -> bool | None:
    """Is this Show's Web Player add-on holding the screen with a browser
    session right now (the `showing` sensor)? None means UNKNOWN — HA down,
    a stale snapshot, or an add-on too old to publish the sensor — and an
    unknown never closes anything: the caller keeps its own backstop."""
    await ensure_fresh()
    if _is_stale(utcnow()):
        return None
    slug = _slug(p)
    if not slug:
        return None
    st = _find_sensors(slug, _raw["states"] or []).get("showing")
    if not st:
        return None
    return st.get("state") == "on"


# --- the EME proof (signal 3, VA's own) -------------------------------------

def _eme_record(db, player_id: int) -> dict | None:
    row = db.get(KV, _EME_KEY.format(player_id))
    if not row:
        return None
    try:
        rec = json.loads(row.value)
        return rec if isinstance(rec, dict) else None
    except (TypeError, ValueError):
        return None


def record_eme_test(db, player_id: int, key_systems) -> None:
    """Seal the EME proof (signal 3) for a Show. VA is the only holder of
    this signal (§11.2): the add-on never carries it. Called by the EME test
    flow (V4+); nothing populates it yet, so `ready` stays honestly false
    until a test is recorded."""
    kv_put(db, _EME_KEY.format(player_id),
           json.dumps({"key_systems": [str(k) for k in key_systems],
                       "checked_at": utcnow().isoformat()}))


def _eme_state(db, player_id: int, now: datetime):
    """(key_systems, ok, reason, code) of the last EME test VA recorded for
    this Show. Only a system that actually passed the test on that Echo is
    ever announced; a record older than EME_MAX_AGE_S is stale → unknown."""
    rec = _eme_record(db, player_id)
    if not rec:
        return [], False, ("no Widevine EME test recorded for this Show yet "
                           "(the add-on and renderer are there)"), "no_eme_test"
    try:
        seen = datetime.fromisoformat(str(rec.get("checked_at") or ""))
    except (TypeError, ValueError):
        return [], False, "the recorded EME test is malformed", "eme_malformed"
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    if (now - seen).total_seconds() > EME_MAX_AGE_S:
        return [], False, "the last EME test is too old — re-run it", "eme_stale"
    systems = [str(k) for k in (rec.get("key_systems") or []) if k]
    if not systems:
        return [], False, "the recorded EME test named no key system", "eme_no_system"
    return systems, True, "", ""


# --- the summary (§V3.2) -----------------------------------------------------

def _summary(enabled, installed, ready, systems, reason, checked, code=""):
    return {"enabled": enabled, "installed": installed, "ready": ready,
            "key_systems": systems, "reason": reason, "checked_at": checked,
            # a stable code beside the prose reason: the SPA translates it
            # (players.webplayer.reasons.*) instead of pasting English into
            # a Spanish UI; the prose stays as the fallback for old clients
            "reason_code": code}


def basic(p) -> dict:
    """A config-only summary for when no HA snapshot is at hand (add/patch
    responses, now_playing): the opt-in is a fact, the rest is not checked
    here. Never claims more than it knows."""
    cfg = _config(p)
    enabled = bool(config.WEBPLAYER_ENABLED and p.kind == "techo5"
                   and cfg.get("webplayer") is True)
    return _summary(enabled, False, False, [],
                    "availability is checked by GET /api/players", None,
                    "config_only")


def availability(db, p, now: datetime | None = None) -> dict:
    """The webplayer summary for one player, derived from the cached HA
    snapshot. Never raises: with no data, stale data or HA down it answers an
    honest «unknown» instead of breaking the player list (§V3.3)."""
    now = now or utcnow()
    cfg = _config(p)
    enabled = bool(config.WEBPLAYER_ENABLED and p.kind == "techo5"
                   and cfg.get("webplayer") is True)

    if p.kind != "techo5":
        return _summary(enabled, False, False, [],
                        "the webplayer only runs on a TECHO5 Show", None,
                        "not_techo5")

    checked = _checked_iso()
    states = _raw["states"]
    if states is None:
        return _summary(enabled, False, False, [],
                        "Home Assistant has not been read yet", checked,
                        "no_ha_read")

    slug = _slug(p)
    if not slug:
        return _summary(enabled, False, False, [],
                        "no play_service to match the add-on to this Show",
                        checked, "no_door")

    sensors = _find_sensors(slug, states)
    if not sensors:
        return _summary(enabled, False, False, [],
                        "webplayer add-on not detected on this Show", checked,
                        "no_addon")

    # The add-on is installed (its sensors exist). From here on, what blocks
    # «ready» is reported in priority order, so the reason is the first thing
    # standing between the Show and a DRM order.
    if _is_stale(now):
        return _summary(enabled, True, False, [],
                        "Home Assistant is unreachable — the last read is "
                        "stale, availability unknown", checked,
                        "stale_read")

    avail = sensors.get("available")
    if avail is None:
        return _summary(enabled, True, False, [],
                        "the add-on does not report renderer availability "
                        "(needs 0.2.0)", checked, "no_available_sensor")
    st = str(avail.get("state") or "")
    if st in ("unavailable", "unknown"):
        return _summary(enabled, True, False, [],
                        "the renderer availability is unknown (stale "
                        "reading)", checked, "renderer_unknown")
    if st != "on":
        return _summary(enabled, True, False, [],
                        "the renderer is not reachable", checked,
                        "renderer_down")

    # Renderer up: the EME proof (signal 3) decides commercial readiness.
    systems, eme_ok, eme_reason, eme_code = _eme_state(db, p.id, now)
    if not eme_ok:
        return _summary(enabled, True, False, [], eme_reason, checked,
                        eme_code)
    return _summary(enabled, True, True, systems, "", checked, "")


# --- the routing decision (§V3.5) -------------------------------------------

ROUTE_BROWSER = "browser"
ROUTE_NATIVE = "native"
ROUTE_WEBPLAYER = "webplayer"
ROUTE_ERROR = "error"
ROUTE_REJECT_GROUP = "reject_group"


def decide(player_kind: str, is_group: bool, is_drm: bool,
           webplayer: dict | None = None, provider_ok: bool = True) -> dict:
    """The §V3.5 routing table as a pure function. No DB, no HA, no side
    effects: the caller hands it facts it already has and gets the road back.

    - ``player_kind``: the destination's kind (browser, techo5, ha, …).
    - ``is_group``:    the request fans out to more than one member.
    - ``is_drm``:      the provider declared a key_system side-effect-free
                       (§V3.4); absence of a declaration is not DRM.
    - ``webplayer``:   the destination's summary from ``availability`` (or
                       None when it wasn't computed).
    - ``provider_ok``: the provider can release an emission individually
                       (§V5). Without it there is no commercial road.

    Returns ``{route, commercial, reason}``. ``commercial`` answers the
    table's third column — may this road open a NEW commercial (DRM) emission
    in this phase? The browser can today (Shaka + Widevine); the Show's
    native player cannot (no license negotiation); the Web Player road is the
    one reserved for it on the Echo, but it is gated until V5 (no individual
    release yet), so it answers False too. Errors and group refusals are not
    commercial roads.
    """
    # Group / ephemeral members with remote DRM: refuse the WHOLE group
    # before launching any member — a half-fanned protected program is worse
    # than a clean 400.
    if is_group and is_drm:
        return {"route": ROUTE_REJECT_GROUP, "commercial": False,
                "reason": "protected content plays on a single screen; a "
                          "group can't fan it out to the Web Player"}
    # Conventional web: the SPA plays it, exactly as before.
    if player_kind == "browser":
        return {"route": ROUTE_BROWSER, "commercial": True, "reason": ""}
    # A provider that can't close an emission individually (or is otherwise
    # incompatible) has no commercial road: disable it rather than open a
    # seat it could never release.
    if is_drm and not provider_ok:
        return {"route": ROUTE_ERROR, "commercial": False,
                "reason": "the provider can't release an emission "
                          "individually, so its commercial road is disabled"}
    # Anything without DRM keeps its native road (TECHO5 included). The native
    # road is the non-DRM one: the Show's native player cannot negotiate a
    # license, so it never opens a commercial emission (that is the Web
    # Player's job, and it is gated until V5).
    if not is_drm:
        return {"route": ROUTE_NATIVE, "commercial": False, "reason": ""}
    # DRM on a single non-browser destination: the Web Player road — but only
    # when the Show opted in AND is ready (add-on + renderer + EME proof).
    wp = webplayer or {}
    if wp.get("enabled") and wp.get("ready"):
        return {"route": ROUTE_WEBPLAYER, "commercial": False,
                "reason": ""}
    # DRM without the add-on, renderer, permission or EME: a clear error, no
    # FFmpeg fallback — a transcode strips nothing and would only serve a
    # dead stream.
    return {"route": ROUTE_ERROR, "commercial": False,
            "reason": wp.get("reason")
            or "this Show is not ready for the Web Player"}
