"""V2: webplayer orders — Firefox asks, the Echo opens, VA orchestrates.

Contract (§5/§11 of ../techo5-va-webplayer/COORDINATION-va-webplayer.md,
validated with the W lane): the order carries a public `launch_id` (UUID v4)
that identifies it but never grants access; the Echo is commanded through the
generic add-on door (`esphome.<slug>_addon_command`, addon `techo5-webplayer`)
with `args` as a JSON string; the play URL is born from a trusted HTTPS
origin — never from the request's Host, never from media or license URLs.

Only one order per destination is live at a time (opening and stopping
included), so a late or foreign control is always recognisable: the add-on
refuses it as a «stale order» (W4) and VA's `finish` never fires a control
for an already-terminal order.

What is NOT here yet (later increments, per the coordination doc): the
individual provider release hooked into `finish` (V5). The claim/
start/events/end flow that lets the screen fetch the playback description
lives in `webplayer_flow` (V4); orders advance through it, and the session
is born with the first reported frames.
"""
import asyncio
import json
import logging
import uuid
from datetime import timedelta
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlmodel import Session, select

from . import config, ha, players
from .db import Player, WebLaunch, engine, utcnow

log = logging.getLogger("vass.webplayer")

WEBPLAYER_ADDON = "techo5-webplayer"

# §5 initial values — proposed, configurable, tested with a simulated clock.
# Only the opening deadline bites in this increment: nothing advances an
# order past `opening` until the events flow arrives (V4), and later phases
# renew `expires_at` with their own deadline when they do.
OPEN_TIMEOUT_S = 30        # open the page
FIRST_FRAME_TIMEOUT_S = 45 # first frame after the claim
REPORT_EVERY_S = 10        # heartbeat while alive
REPORT_TIMEOUT_S = 40      # expire without reports
# route A handoff: once the page has handed the browser to the provider, no
# page remains to heartbeat — the order lives as long as a long movie can
# (the add-on's `showing` sensor is the live truth; this deadline is only
# the backstop that never lets a ghost order hold a screen forever).
NAVIGATE_LIVE_S = 6 * 3600

# §5 states. Live = the destination is committed to the order (a second
# order gets 409 busy); terminal = the destination is free again.
ACTIVE_STATES = ("opening", "authorizing", "loading", "playing",
                 "paused", "stopping")
TERMINAL_STATES = ("stopped", "error")


# --- the trusted origin -------------------------------------------------------

def launch_origin() -> str | None:
    """Trusted HTTPS origin for launch URLs (V3 §7). VASS_WEBPLAYER_ORIGIN
    wins; otherwise VASS_PUBLIC_URL only when that one is already HTTPS — a
    plain-HTTP public URL never qualifies (the Echo must not open a page
    over plain HTTP). A value that isn't a clean HTTPS origin is rejected,
    not sanitized: a launch on the wrong origin is worse than no launch.
    Never derived from the request's Host."""
    raw = (config.WEBPLAYER_ORIGIN or "").strip()
    if not raw:
        raw = (config.PUBLIC_URL or "").strip()
    if not raw:
        return None
    p = urlparse(raw)
    if (p.scheme == "https" and p.netloc and not p.path.strip("/")
            and not p.query and not p.fragment and not p.username):
        return raw.rstrip("/")
    log.warning("webplayer: ignoring untrusted origin %r "
                "(need a clean HTTPS origin, e.g. https://va.example.org)", raw)
    return None


def launch_url(launch_id: str) -> str:
    """The exact three-segment path the add-on extracts the order id from
    (§11.1): no query, no fragment, nothing else."""
    origin = launch_origin()
    if not origin:
        raise HTTPException(503, "no trusted HTTPS origin for webplayer "
                            "launches: set VASS_WEBPLAYER_ORIGIN to an HTTPS "
                            "origin (a plain-HTTP VASS_PUBLIC_URL doesn't "
                            "qualify)")
    return f"{origin}/player/r/{launch_id}"


# --- the destination ----------------------------------------------------------

def order_route(m) -> bool:
    """May this destination take a webplayer order? The per-destination
    opt-in (V3 §1), off by default, techo5 only. The flag key lives in
    config_json and discovery never touches it (it is not a _DISC_KEYS key,
    so a HA rename doesn't erase it)."""
    return (config.WEBPLAYER_ENABLED and m.kind == "techo5"
            and players.config_of(m).get("webplayer") is True)


def addon_door(m) -> str:
    """The destination's generic addon_command action: the same slug its
    play_video carries (vasspick._slug's rule). Raises when the player has
    no play_service to derive it from — checked BEFORE reserving an order,
    so a misconfigured destination fails without leaving a reservation."""
    ps = str(players.config_of(m).get("play_service") or "")
    if not (ps.startswith("esphome.") and ps.endswith("_play_video")):
        raise HTTPException(400, f"{m.name} has no add-on door: without a "
                            "play_service there is no slug to command the "
                            "webplayer add-on through")
    return f"esphome.{ps.split('.')[1][:-len('_play_video')]}_addon_command"


# --- the add-on channel -------------------------------------------------------

async def send_command(m, command: str, args: dict | None = None) -> None:
    """One command to the techo5-webplayer add-on through the generic door.
    `args` rides as a JSON string — the add-on's contract (§5)."""
    domain, service = addon_door(m).split(".", 1)
    await ha.call_service(ha.ha_url(), ha.ha_token(), domain, service,
                          {"addon": WEBPLAYER_ADDON, "command": command,
                           "args": json.dumps(args or {})})


async def send_play(m, url: str, profile: str = "") -> None:
    args = {"url": url}
    if profile:
        # route A: the browser wakes up in the provider's profile — the one
        # holding this device's own sign-in (never a copied session).
        args["provider"] = profile
    await send_command(m, "play", args)


async def send_stop(m, launch_id: str = "") -> None:
    """Scoped stop when the order's id is known (W4 §11.1): a late or
    foreign stop is refused as a «stale order» and the live session is never
    touched. Without an id (or an add-on too old to know it) the stop closes
    whatever session is open — the physical-stop semantics. An add-on that
    doesn't know launch_id yet refuses the scoped form: degrade to the
    unscoped stop rather than fail the close."""
    args = {"launch_id": launch_id} if launch_id else {}
    try:
        await send_command(m, "stop", args)
    except ha.HAError:
        if not launch_id:
            raise
        log.warning("webplayer: %s refused the scoped stop, retrying unscoped",
                    m.name)
        await send_command(m, "stop", {})


async def send_transport(m, verb: str, launch_id: str = "") -> None:
    """pause/resume on the add-on, scoped to the order when the id is known
    (a stale control is refused and the live session untouched). The
    firmware's pause_video would target the native player, never the browser
    page: a webplayer session pauses here or not at all."""
    args = {"launch_id": launch_id} if launch_id else {}
    await send_command(m, verb, args)


# --- classification (side-effect free) ---------------------------------------

async def requirements_of(target: dict) -> dict | None:
    """What playing this target needs, declared side-effect-free (V3 §4):
    the provider's `playback_requirements(ref)` through the registry's
    isolation (timeout, circuit breaker). None when the provider doesn't
    declare it — absence of metadata preserves the legacy behavior, and the
    core never infers DRM from target hints or client capabilities."""
    from .plugins import registry
    provider = str(target.get("provider") or "")
    ref = str(target.get("ref") or "")
    if not provider or not ref:
        return None
    try:
        return await registry.playback_requirements(provider, ref)
    except Exception:                    # a broken provider adds nothing
        return None                      # (and never blocks the legacy road)


def _clean_navigate(url) -> str:
    """A route-A handoff URL, accepted only as a clean https URL (no
    userinfo, no javascript:, nothing exotic). Anything else is dropped
    entirely — the order then takes the legacy road rather than handing the
    browser to a half-trusted target."""
    raw = str(url or "")[:500]
    if not raw:
        return ""
    p = urlparse(raw)
    if p.scheme != "https" or not p.netloc or "@" in p.netloc:
        log.warning("webplayer: ignoring untrusted navigate URL %r", raw[:120])
        return ""
    return raw


# --- orders -------------------------------------------------------------------

def live_order(db: Session, player_id: int) -> WebLaunch | None:
    """The destination's live order, if any (opening and stopping included:
    one order per destination at a time)."""
    return db.exec(select(WebLaunch).where(
        WebLaunch.player_id == player_id,
        WebLaunch.state.in_(ACTIVE_STATES))).first()


def sweep(db: Session, player_id: int | None = None) -> int:
    """Expire orders past their phase deadline (V2 §2: a restart recovers or
    expires the order — it never replays it). The opening timer only bites
    while the order is still opening; phases that advance renew
    `expires_at` with their own deadline. Returns how many were expired.
    An expired order that already opened a session closes it too (V4): the
    report deadline is the backstop that retires a page which disappeared —
    the playback is reported stopped even if the provider's release is still
    pending (§V4.5)."""
    q = select(WebLaunch).where(WebLaunch.state.in_(ACTIVE_STATES))
    if player_id is not None:
        q = q.where(WebLaunch.player_id == player_id)
    now = utcnow()
    n = 0
    for o in db.exec(q).all():
        if o.expires_at and o.expires_at < now:
            o.state = "error"
            o.error = "expired"
            db.add(o)
            n += 1
            close_order_session(db, o, "stopped")
    if n:
        db.commit()
    return n


def close_order_session(db: Session, o: WebLaunch, final: str) -> None:
    """Close the order's playback session (and keep its position pointed for
    the watch state). Idempotent: an already-closed session is left alone.
    Lazy import: watch pulls playback at tick time, and playback pulls
    webplayer — the cycle must stay at call time, never at module load."""
    if not o.session_id:
        return
    from . import watch
    from .db import PlaybackSession
    s = db.get(PlaybackSession, o.session_id)
    if not s or s.state != "playing":
        return
    watch.persist_session(db, s, s.position_s)
    s.state = final
    db.add(s)
    db.commit()


# --- V5: the periodic sweeper --------------------------------------------------
#
# Expiry was lazy: `sweep` only ran on the flow API's own calls and at startup,
# so an order whose deadline passed with nobody calling stayed `playing` (or
# `opening`) forever — holding its destination AND its provider seat (the live
# finding of 23-12: the order stopped reporting, passed its deadline, and lived
# until a manual stop). The sweeper is the timer that closes what the deadlines
# promise: the same full close `finish` does — scoped stop, session close,
# individual provider release, flow burn — and it NEVER replays anything.

SWEEP_INTERVAL_S = 20        # a passed deadline waits at most this long
_REAP_WINDOW_S = 6 * 3600    # how far back the sweeper completes lazy closes

# states a closer may claim: `stopping` is deliberately out — an in-flight
# finish() owns those orders and is about to land them.
_CLAIMABLE = tuple(s for s in ACTIVE_STATES if s != "stopping")


def _claim_expired(db: Session, launch_id: str) -> bool:
    """Atomically mark a live order expired: the conditional UPDATE is the
    arbiter between concurrent closers (two sweeps, a sweep and a finish).
    False when the order was not live anymore — someone else closed it, and
    the close must not happen twice."""
    res = db.execute(
        WebLaunch.__table__.update()
        .where(WebLaunch.launch_id == launch_id,
               WebLaunch.state.in_(_CLAIMABLE))
        .values(state="error", error="expired"))
    db.commit()
    return res.rowcount == 1


async def _close_expired(db: Session, o: WebLaunch) -> None:
    """The full close of an expired order — what finish() does, with the
    `error/expired` verdict: a best-effort scoped stop (the page may already
    be gone; the add-on answers an honest no-op), the session retired with
    its position, the provider emission freed and the flow state burned.
    Never replays: an expired order is dead, the screen comes back.

    When the order holds a provider seat, the flow claim is the ownership
    token of the close: whoever burns the flow fires the stop and the
    release; a concurrent closer that finds it gone does nothing — the
    emission is freed exactly once even when two sweeps race."""
    from . import webplayer_flow
    flow = None
    if o.release == "active":
        flow = webplayer_flow.claim_flow(db, o.launch_id)
        if flow is None:
            return                 # another closer owns this order's close
    player = db.get(Player, o.player_id)
    if player:
        try:
            await send_stop(player, o.launch_id)
        except Exception as e:               # noqa: BLE001 — the expiry
            log.warning("webplayer: expiry stop for %s failed (%s)",  # stands:
                        o.launch_id, e)      # VA's side closes anyway
    close_order_session(db, o, "stopped")
    if o.release == "active":
        await webplayer_flow.release_provider(db, o, flow)
    webplayer_flow.drop_flow(db, o.launch_id)
    log.info("webplayer: order %s expired (deadline passed — closed for "
             "real, never replayed)", o.launch_id)


async def sweep_expired(db: Session) -> int:
    """One full sweeper pass (V5). Three fronts:

    1. live orders whose deadline passed with no API call to sweep them —
       claimed first (the conditional UPDATE: a concurrent sweep never closes
       the same order twice) and closed for real: scoped stop + session +
       provider release + flow burn.
    2. orders a lazy `sweep` already marked `error/expired` but could only
       half-close (it is sync: no stop, no release) whose provider seat is
       still `active` and whose flow is still there — the close is completed
       here, exactly once (the flow burn is what marks it done).
    3. route-A navigate orders whose screen has closed the browser: no page
       heartbeats a handoff, so the add-on's `showing` sensor is the truth
       and the sweeper is what notices.

    It never replays anything: an expired order dies, it never plays again."""
    from . import webplayer_flow
    now = utcnow()
    n = 0
    q = select(WebLaunch).where(WebLaunch.state.in_(_CLAIMABLE),
                                WebLaunch.expires_at.is_not(None),
                                WebLaunch.expires_at < now)
    for o in db.exec(q).all():
        if not _claim_expired(db, o.launch_id):
            continue                     # another closer won: no duplicates
        db.refresh(o)
        await _close_expired(db, o)
        n += 1
    # the lazy sweep's leftovers: expired, provider seat still held, recent
    # (this window is the sweeper's own working set, not the history) and
    # with the flow still alive — the marker that the close was never finished
    q2 = select(WebLaunch).where(
        WebLaunch.state == "error", WebLaunch.error == "expired",
        WebLaunch.release == "active",
        WebLaunch.expires_at >= now - timedelta(seconds=_REAP_WINDOW_S))
    for o in db.exec(q2).all():
        if webplayer_flow._flow(db, o.launch_id) is None:
            continue                     # already fully closed (legacy road)
        await _close_expired(db, o)
        n += 1
    # front 3 (route A): a navigate order has no page to heartbeat — the
    # add-on's `showing` sensor is its live truth. The screen closed the
    # browser (movie over, physical stop, Netflix exited): close the order.
    # Unknown (HA down, ancient add-on) never closes anything — the long
    # handoff deadline is that order's backstop. The grace keeps the race
    # honest: `showing` turns on when the session starts, and a just-born
    # order must not be judged on a snapshot older than its own birth.
    from . import webplayer_status
    grace = now - timedelta(seconds=60)
    q3 = select(WebLaunch).where(
        WebLaunch.state.in_(("playing", "paused")),
        WebLaunch.navigate != "",
        WebLaunch.created_at <= grace)
    for o in db.exec(q3).all():
        player = db.get(Player, o.player_id)
        if player is None:
            continue
        if await webplayer_status.showing(player) is False:
            await finish(db, o.launch_id, reason="screen closed")
            n += 1
    return n


_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_sweep_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _sweep_loop():
    # the lifespan already swept at startup; from here the timer owns the
    # deadlines, so an order whose page disappeared dies within one interval
    # even if nobody ever calls the API again
    while True:
        await asyncio.sleep(SWEEP_INTERVAL_S)
        try:
            with Session(engine) as db:
                await sweep_expired(db)
        except Exception as e:           # noqa: BLE001 — no news every 20 s
            log.debug("webplayer sweep: %s", e)


def order_json(o: WebLaunch, player) -> dict:
    """The order as Firefox receives it (§5.2): browser:false, via,
    launch_id, state — and never the media (no url, no drm, no tracks)."""
    return {"ok": True, "browser": False, "via": "webplayer",
            "launch_id": o.launch_id, "state": o.state,
            "title": o.title,
            "player": player.name if player else f"#{o.player_id}",
            "item_key": o.item_key}


async def create_order(db: Session, user_id: int, player, target: dict,
                       request_id: str = "", watch_kind: str = "",
                       req: dict | None = None) -> dict:
    """Create the pending order and reserve the destination, then send the
    play through HA. The reservation is durable BEFORE the network call, so
    a crash in between leaves a recoverable order instead of a ghost; an HA
    failure releases the reservation (the order goes terminal) and leaves
    any existing playback untouched.

    `req` is the provider's side-effect-free playback declaration
    (requirements_of). When it carries a clean https `navigate` URL the order
    is a route-A handoff: no stream is ever resolved, the claimed page jumps
    the browser to that URL, and `profile` tells the renderer which browser
    profile holds this device's own sign-in."""
    sweep(db, player.id)                     # expired orders free the player
    rid = str(request_id or "").strip()
    if rid:
        prev = db.exec(select(WebLaunch).where(
            WebLaunch.request_id == rid)
            .order_by(WebLaunch.created_at.desc())).first()
        if prev:
            # the same logical request already happened: the same order,
            # whatever its state (idempotency, §5)
            return order_json(prev, db.get(Player, prev.player_id))
    busy = live_order(db, player.id)
    if busy:
        raise HTTPException(409, f"{player.name} already has a webplayer "
                            f"order ({busy.launch_id}, {busy.state}); stop "
                            "it before launching another")
    # fail before reserving if the destination can't be commanded
    addon_door(player)
    # route A handoff: a provider that declares a clean https navigate URL
    # wants the device's browser, not a stream. Anything malformed is
    # dropped, not sanitized — a handoff to a half-trusted URL is worse
    # than the legacy road.
    navigate, profile = "", ""
    if isinstance(req, dict):
        navigate = _clean_navigate(req.get("navigate"))
        if navigate:
            profile = str(req.get("profile") or "")[:32]
    launch_id = str(uuid.uuid4())
    url = launch_url(launch_id)              # 503 without a trusted origin
    o = WebLaunch(launch_id=launch_id, user_id=user_id, player_id=player.id,
                  item_ref=f"{target.get('kind')}:{target}",
                  title=str(target.get("title") or ""), request_id=rid,
                  watch_kind=str(watch_kind or ""),
                  navigate=navigate, profile=profile,
                  state="opening",
                  expires_at=utcnow() + timedelta(seconds=OPEN_TIMEOUT_S))
    db.add(o)
    db.commit()
    try:
        await send_play(player, url, profile)
    except Exception as e:                   # HA error or timeout (§5):
        o.state = "error"                    # release the reservation,
        o.error = f"launch failed: {e}"[:200]  # keep a sanitized reason
        db.add(o)
        db.commit()
        raise HTTPException(502, f"the webplayer add-on didn't accept the "
                            f"order: {e}")
    return order_json(o, player)


async def finish(db: Session, launch_id: str, reason: str = "user") -> dict:
    """The centralized close of an order (V5 §1): idempotent, tolerant of
    concurrent calls, no global lock held over the network. A late finish of
    an already-terminal order is an honest no-op — it never fires a control
    and never touches another order (only one order per destination is live
    at a time). The screen failing must not keep the order open: VA closes
    its side, says so in the log, and the physical stop still works on the
    device. The order's session closes with it (position kept for the watch
    state), and the flow's transient state burns — a closed order never keeps
    a live credential. The individual provider release runs here (V5): the
    order's `release` column carries the provider's verdict — `released`,
    `pending` or `unknown` — and a pending release never keeps the order
    open: the playback is reported stopped either way (§V4.5)."""
    o = db.get(WebLaunch, launch_id)
    if not o:
        raise HTTPException(404, "unknown launch")
    if o.state in TERMINAL_STATES:
        return {"ok": True, "launch_id": launch_id, "state": o.state}
    player = db.get(Player, o.player_id)
    o.state = "stopping"                     # blocks new starts of this order
    db.add(o)
    db.commit()
    control_error = ""
    if player:
        try:
            await send_stop(player, launch_id)
        except Exception as e:
            # §V4.4: a failed control leaves a VISIBLE error — VA closes its
            # side anyway (the screen failing must not keep the order open),
            # the reason travels with the answer, and the page's telemetry
            # (or the report deadline) is what finally retires it.
            control_error = str(e)[:200]
            log.warning("webplayer: stop for %s failed (%s): closing VA's "
                        "side anyway", launch_id, e)
    o.state = "stopped"
    db.add(o)
    db.commit()
    close_order_session(db, o, "stopped")
    from . import webplayer_flow
    # V5/P: free the provider emission this order opened (exactly once,
    # before the flow state burns — the playback_id lives there).
    await webplayer_flow.release_provider(db, o,
                                          webplayer_flow._flow(db, launch_id))
    webplayer_flow.drop_flow(db, launch_id)
    log.info("webplayer: order %s finished (%s)", launch_id, reason)
    out = {"ok": True, "launch_id": launch_id, "state": "stopped"}
    if control_error:
        out["control_error"] = control_error
    return out
