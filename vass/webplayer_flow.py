"""V4: the webplayer launch flow — the screen claims, VA resolves once and
the page reports frames.

This is the flow V2 deliberately left out (§V4 of the coordination doc): the
order exists (`opening`) until the screen claims it. The claim is the whole
authorization — there is NO approval code: the owner runs a trusted home where
the trigger is voice (Assist → VA), never a human typing a code in front of
the SPA. So the claim hands the screen its credential (the token that signs
its further calls) and the flow resolves the target right away — the provider
opens exactly one emission — and hands the description to the claimed
instance. From the first presented frames a single PlaybackSession lives on
the Echo's name (no private links in stream_url), and every state the page
reports (renewing its own deadline) is what keeps it honest: a page that
disappears expires, it never replays.

The flow's transient state (the screen's claim token, the event sequence, the
resolved description) lives in the KV — the project's protected storage
mechanism — under one key per order, and dies with it. Nothing secret rides
the order row or any response except the claimant itself.

The resolve runs with a BROWSER view of the destination: the Echo's page is
the Web player surface (that is the whole point of the order), so the DRM
gate and the relay URLs behave exactly like the SPA's — every URL is then
repointed to the trusted launch origin, because the base the resolve was born
from (PUBLIC_URL, a plain-HTTP LAN address) is not what the Echo trusts.

Timing follows the shared contract (§5, the same values the W lane tests):
30 s to open, 45 s to the first frame after the claim, a heartbeat every 10 s
(even paused) and 40 s without reports = expired. The server's own clock is
the only clock that counts: a client with a fast clock cannot stretch a
deadline (its timestamps are never trusted).
"""
import json
import logging
import re
import secrets
import uuid
from datetime import timedelta
from urllib.parse import urlparse, urlunparse

from fastapi import HTTPException
from sqlmodel import Session, select

from . import config, playback, players, webplayer, webplayer_status
from .db import KV, PlaybackSession, Player, WebLaunch, kv_put, utcnow

log = logging.getLogger("vass.webplayer_flow")

# claim attempts per order before its door closes for good (§V2.3: short
# expiry, attempt limit, single use)
MAX_CLAIMS = 5

_FLOW_KEY = "webplayer:flow:{}"

# page-reported states the events endpoint accepts (§V4.5): waiting/buffering
# is NOT an end, and only presented frames make a playback «playing».
_EVENT_STATES = ("playing", "paused", "waiting", "ended", "error")


# --- the flow's transient state (KV, one key per order) ----------------------

def _flow(db: Session, launch_id: str) -> dict | None:
    row = db.get(KV, _FLOW_KEY.format(launch_id))
    if not row:
        return None
    try:
        f = json.loads(row.value)
        return f if isinstance(f, dict) else None
    except (TypeError, ValueError):
        return None


def _flow_put(db: Session, launch_id: str, flow: dict) -> None:
    kv_put(db, _FLOW_KEY.format(launch_id), json.dumps(flow))


def drop_flow(db: Session, launch_id: str) -> None:
    """Burn the order's flow state (challenge, token, description). Public:
    the centralized close (webplayer.finish) and the sweep call it, so a
    closed or expired order never keeps a live credential around."""
    db.execute(KV.__table__.delete().where(KV.key == _FLOW_KEY.format(launch_id)))
    db.commit()


def claim_flow(db: Session, launch_id: str) -> dict | None:
    """Atomically take ownership of the order's flow: read and burn in one
    conditional step (the DELETE's rowcount is the arbiter). The winner owns
    the close — the provider release fires exactly once even when two closers
    race (a sweeper pass against a lazy sweep's leftover); the loser gets
    None and must do nothing."""
    key = _FLOW_KEY.format(launch_id)
    row = db.get(KV, key)
    flow = None
    if row:
        try:
            f = json.loads(row.value)
            flow = f if isinstance(f, dict) else None
        except (TypeError, ValueError):
            flow = None
    res = db.execute(KV.__table__.delete().where(KV.key == key))
    db.commit()
    return flow if res.rowcount == 1 else None


def _live(db: Session, launch_id: str) -> WebLaunch:
    """The order, refused (404) when it is not an order at all."""
    o = db.get(WebLaunch, launch_id)
    if not o:
        raise HTTPException(404, "unknown launch")
    return o


def _token_ok(o: WebLaunch, flow: dict | None, token: str) -> bool:
    """The screen's claim token, constant-time compared. An order with no
    live challenge (never claimed, or consumed by a terminal state) has no
    valid token."""
    if not flow or not token:
        return False
    return secrets.compare_digest(str(flow.get("token") or ""), str(token))


# --- claim: the screen asks to be heard --------------------------------------

def claim(db: Session, launch_id: str) -> dict:
    """The screen claims the order and gets its credential (§V2.3 minus the
    challenge): the order must be live and still `opening`, and the attempts
    have not run out. There is no approval code — the owner runs a trusted
    home where the trigger is voice, so the claim IS the authorization. It
    returns the token that signs this instance's further calls and nothing
    else: no title, no reference."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    webplayer.sweep(db)                    # a passed deadline is never claimable
    o = _live(db, launch_id)
    flow = _flow(db, launch_id)
    if o.state in webplayer.TERMINAL_STATES:
        raise HTTPException(409, "this launch is no longer active")
    if o.state != "opening":
        # already claimed: a second client claiming the same order gets
        # nothing — only the claimed instance continues
        raise HTTPException(409, "this launch already has a screen "
                                 f"({o.state})")
    claims = int((flow or {}).get("claims") or 0) + 1
    if claims > MAX_CLAIMS:
        raise HTTPException(409, "too many claim attempts for this launch")
    token = secrets.token_urlsafe(24)
    _flow_put(db, launch_id, {"token": token, "claims": claims,
                              "last_seq": 0})
    o.state = "loading"
    # §5: 45 s from the claim to the first frame (no approval step in between)
    o.expires_at = utcnow() + timedelta(seconds=webplayer.FIRST_FRAME_TIMEOUT_S)
    db.add(o)
    db.commit()
    log.info("webplayer: order %s claimed (auto-approved)", launch_id)
    return {"ok": True, "state": o.state, "token": token}


def state(db: Session, launch_id: str) -> dict:
    """The order's public state — what the screen page (and the shell) read.
    Never carries content data: no title, no reference, no media."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    webplayer.sweep(db)
    o = _live(db, launch_id)
    out = {"ok": True, "state": o.state}
    if o.state in webplayer.TERMINAL_STATES:
        out["error"] = o.error or ""
        out["release"] = o.release
    return out


# --- start: the authorized instance gets the description (once) --------------

def _repoint(url: str, origin: str) -> str:
    """The same path on the trusted launch origin: the resolve hands out URLs
    born from VASS's base (which may be a plain-HTTP LAN address), but the
    Echo's page only trusts the launch origin — over plain HTTP a browser
    blocks the media as mixed content."""
    if not url:
        return url
    p = urlparse(url)
    o = urlparse(origin)
    return urlunparse((o.scheme, o.netloc, p.path, p.params, p.query,
                        p.fragment))


async def start(db: Session, launch_id: str, token: str) -> dict:
    """The claimed screen asks for the playback description (§5 step 4):
    VA resolves the target exactly once (the provider opens one emission,
    release tracked as active), repoints every URL to the trusted launch
    origin and hands it back. A repeat of /start returns the same
    description — it never opens a second playback. A foreign token gets
    nothing (403), a dead screen expires before this point."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    webplayer.sweep(db)
    o = _live(db, launch_id)
    flow = _flow(db, launch_id)
    if not _token_ok(o, flow, token):
        raise HTTPException(403, "this screen is not the claimed instance "
                                 "of the launch")
    if flow.get("desc"):
        # idempotent: the description is cached for this instance — a repeat
        # returns it whatever the order's state became since (a navigate
        # handoff is already `playing` the moment its description was born).
        return {"ok": True, "state": o.state, **(flow["desc"] or {})}
    if o.state != "loading":
        raise HTTPException(409, "the launch is not ready for playback "
                                 f"({o.state})")
    if o.navigate:
        # route A handoff: there is no stream to resolve and no emission to
        # open — the page jumps this very browser to the provider's watch
        # URL and the device plays with its own session and its own Widevine
        # (release stays `not_opened`: VA opened nothing to release). From
        # here no page remains to heartbeat: the order lives until the screen
        # closes (the sweeper reads the add-on's `showing` sensor) or the
        # long handoff deadline passes — never a ghost holding the screen.
        desc = {"navigate": o.navigate, "title": o.title or ""}
        flow["desc"] = desc
        _flow_put(db, launch_id, flow)
        o.state = "playing"
        o.expires_at = utcnow() + timedelta(seconds=webplayer.NAVIGATE_LIVE_S)
        db.add(o)
        db.commit()
        _open_session(db, o)
        log.info("webplayer: order %s handed the browser to %s",
                 launch_id, o.navigate[:120])
        return {"ok": True, "state": o.state, **desc}
    player = db.get(Player, o.player_id)
    target = playback._target_from_ref(o.item_ref or "")
    if not player or not target:
        o.state = "error"
        o.error = "the launch lost its player or target"
        db.add(o)
        db.commit()
        raise HTTPException(500, "the launch lost its player or target")
    origin = webplayer.launch_origin() or ""
    # the Echo's page IS the Web player surface: resolve as a browser, so the
    # DRM gate and the relay URLs are exactly the SPA's. The base the URLs
    # are born from gets repointed to the trusted origin below.
    view = Player(id=player.id, name=player.name, kind="browser",
                  profile_json=player.profile_json,
                  config_json=player.config_json, builtin=player.builtin)
    # V5/P: a plugin emission opens through the individual-release door when
    # the provider has one — VA owns the playback_id, binds it to this order
    # and frees exactly this emission on close. Providers without the door
    # answer None and take the legacy resolve (release stays honest `active`).
    pid = ""
    if target.get("kind") == "plugin":
        pid = uuid.uuid4().hex
    try:
        r = await playback.resolve(db, None, target, view, playback_id=pid)
    except HTTPException as e:
        await fail_order(db, launch_id, f"resolve failed: {e.detail}"[:200])
        raise HTTPException(e.status_code, "the content could not be "
                                           f"prepared: {e.detail}") from e
    except Exception as e:                 # noqa: BLE001 — a broken provider
        await fail_order(db, launch_id, f"resolve failed: {e}"[:200])
        raise HTTPException(502, "the content could not be prepared") from e
    desc = {"title": str(r.get("title") or ""),
            "via": str(r.get("via") or ""),
            "duration": int(r.get("duration") or 0)}
    if r.get("thumb"):
        desc["thumb"] = str(r["thumb"])
    url = _repoint(str(r.get("url") or ""), origin)
    if not url:
        await fail_order(db, launch_id, "resolve returned no URL")
        raise HTTPException(502, "the content could not be prepared")
    desc["url"] = url
    drm = r.get("drm")
    if drm:
        # the license endpoint is already OUR relay; it rides too
        desc["drm"] = {"keySystem": str(drm.get("keySystem") or ""),
                       "license": _repoint(str(drm.get("license") or ""),
                                           origin)}
        if drm.get("cert"):
            desc["drm"]["cert"] = str(drm["cert"])
        if drm.get("tolerate_restricted"):
            desc["drm"]["tolerate_restricted"] = True
    if r.get("tracks"):
        desc["tracks"] = r["tracks"]
    # the DVR window the relay probed (live): the remote seek caps to it (V5)
    if r.get("dvr_seconds"):
        desc["dvr_seconds"] = int(r["dvr_seconds"])
    # the player's global quality cap: the webplayer can't transcode DRM, so
    # the height cap rides to the page as Shaka's maxHeight (0/absent = none)
    vh = players.darr_norm_of(player).get("vh") or 0
    if vh:
        desc["max_height"] = int(vh)
    flow["desc"] = desc
    bound = str(r.get("_playback_bound") or "")
    if bound:
        # the emission opened through the release door: remember exactly
        # which provider playback this order owns (V5/P)
        flow["provider"] = str(target.get("provider") or "")
        flow["playback_id"] = bound
    _flow_put(db, launch_id, flow)          # the description is cached for
    o.release = "active"                   # this instance: a repeat of
    db.add(o)                              # /start never re-resolves
    db.commit()
    log.info("webplayer: order %s started (one emission opened)", launch_id)
    return {"ok": True, "state": o.state, **desc}


# --- the first real frames ----------------------------------------------------

def _open_session(db: Session, o: WebLaunch) -> PlaybackSession:
    """One PlaybackSession per order, born with the first presented frames
    (§V4.3): the Echo's player_id, the ORIGINAL user, the reference and the
    metadata — and never a private link (stream_url stays empty: the media
    rides the relay token, which lives in the flow, not in the history).
    Only this destination's previous session is superseded; other players
    are never touched."""
    if o.session_id:
        s = db.get(PlaybackSession, o.session_id)
        if s:
            return s
    target = playback._target_from_ref(o.item_ref or "") or {}
    for old in db.exec(select(PlaybackSession).where(
            PlaybackSession.player_id == o.player_id,
            PlaybackSession.state == "playing")).all():
        old.state = "stopped"
        db.add(old)
    s = PlaybackSession(user_id=o.user_id, player_id=o.player_id,
                        item_ref=o.item_ref or "",
                        item_key=o.item_key or playback.watch.item_key_of(target),
                        title=o.title or "",
                        watch_kind=o.watch_kind or "",
                        state="playing", via_proxy=False,
                        source=playback.source_label(target),
                        stream_url="",           # no private links in history
                        duration_s=0)
    db.add(s)
    db.commit()
    db.refresh(s)
    o.session_id = s.id
    db.add(o)
    db.commit()
    log.info("webplayer: order %s opened its session #%s", o.launch_id, s.id)
    return s


def _session_meta(db: Session, o: WebLaunch) -> dict:
    """The metadata the session keeps for the history: what the resolve
    announced (title/thumb/duration) grafted over the order's own. The flow
    caches it next to the description when /start ran."""
    flow = _flow(db, o.launch_id) or {}
    desc = flow.get("desc") or {}
    return {"title": str(desc.get("title") or o.title or ""),
            "thumb": str(desc.get("thumb") or ""),
            "duration": int(desc.get("duration") or 0)}


def _sanitize_error(raw) -> str:
    """The page reports an error CODE, never free text: only the known kinds
    survive (describeError().kind and the video element's own error); any
    other string — a compromised page smuggling data — becomes
    «unspecified». The order's error is shown to the user, so nothing that
    was not declared rides it."""
    t = str(raw or "").strip().lower()
    return t if t in ("gesture", "cdm", "license", "network", "fatal",
                      "video") else "unspecified"


def _num(v) -> int | None:
    """A reported number in whole seconds, or None when it was NOT reported.
    V5: a beat that carries no position never rewrites the last real one —
    the session keeps the position the page actually reported (the old code
    defaulted to 0 and the heartbeat, which carried none, zeroed the clock)."""
    if v is None:
        return None
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return None


# --- events: the page's telemetry --------------------------------------------

async def events(db: Session, launch_id: str, token: str, body: dict) -> dict:
    """One telemetry beat from the authorized instance (§V4.5): sequence,
    state, position, duration. Old sequences are refused (a late event must
    never rewrite history); the server's clock is the only clock — the
    client's timestamps are never trusted, so a fast clock cannot stretch a
    deadline. The first `playing` beat (frames presented) opens the single
    session; every beat renews the 40 s report deadline."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    o = _live(db, launch_id)
    flow = _flow(db, launch_id)
    if not _token_ok(o, flow, token):
        raise HTTPException(403, "this screen is not the claimed instance "
                                 "of the launch")
    if o.state not in ("loading", "playing", "paused"):
        raise HTTPException(409, f"the launch is not playing ({o.state})")
    st = str(body.get("state") or "")
    if st not in _EVENT_STATES:
        raise HTTPException(400, f"unknown event state: {st}")
    try:
        seq = int(body.get("seq") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "seq must be a number") from None
    if seq <= int(flow.get("last_seq") or 0):
        # a late or repeated beat: refused, the state stands
        raise HTTPException(409, "stale event (sequence already seen)")

    def beat(new_state: str | None = None) -> dict:
        flow["last_seq"] = seq
        if new_state:
            o.state = new_state
        o.last_report = utcnow()
        # §5: 40 s without reports = expired — the only reliable guarantee
        # when a page disappears (pagehide/sendBeacon alone never do)
        o.expires_at = utcnow() + timedelta(seconds=webplayer.REPORT_TIMEOUT_S)
        _flow_put(db, launch_id, flow)
        db.add(o)
        db.commit()
        return {"ok": True, "state": o.state}

    if st == "playing":
        s = _open_session(db, o)
        meta = _session_meta(db, o)
        if not s.title and meta["title"]:
            s.title = meta["title"]
        if not s.thumb and meta["thumb"]:
            s.thumb = meta["thumb"]
        if not s.duration_s and meta["duration"]:
            s.duration_s = meta["duration"]
        pos = _num(body.get("position"))
        if pos is not None:
            s.position_s = pos
        d = _num(body.get("duration"))
        if d:
            s.duration_s = d
        db.add(s)
        db.commit()
        return beat("playing")
    if st == "paused":
        if o.state == "loading":
            # paused before the first frame: still loading, the beat counts
            return beat(None)
        return beat("paused")
    if st == "waiting":
        # buffering is not an end (§5): the state stands, the deadline renews
        flow["buffering"] = True
        return beat(None)
    if st == "ended":
        # the video finished on its own: the order closes, the session is
        # «done», and the watch state keeps the position
        s = db.get(PlaybackSession, o.session_id) if o.session_id else None
        if s is not None:
            pos = _num(body.get("position"))
            if pos is not None:
                s.position_s = pos
            playback.watch.persist_session(db, s, s.position_s)
            s.state = "done"
            db.add(s)
            db.commit()
        out = await webplayer.finish(db, launch_id, reason="ended")
        drop_flow(db, launch_id)
        return {"ok": True, "state": out["state"], "ended": True}
    # error: the page says it died (a code, never text). The order goes
    # terminal with the reason kept; the session, if any, is stopped; and a
    # best-effort scoped stop frees the physical screen (a failure there
    # never keeps the order open — §5).
    o.state = "error"
    o.error = f"page error {_sanitize_error(body.get('error'))}"
    o.last_report = utcnow()
    db.add(o)
    db.commit()
    webplayer.close_order_session(db, o, "stopped")
    player = db.get(Player, o.player_id)
    if player:
        try:
            await webplayer.send_stop(player, launch_id)
        except Exception as e:             # noqa: BLE001 — the screen is
            log.warning("webplayer: error cleanup for %s failed (%s)",  #
                        launch_id, e)      # already terminal in VA's side
    await release_provider(db, o, flow)
    drop_flow(db, launch_id)
    log.info("webplayer: order %s errored from the page (%s)",
             launch_id, o.error)
    return {"ok": True, "state": "error", "error": o.error}


async def release_provider(db: Session, o: WebLaunch, flow: dict | None) -> None:
    """V5/P: free exactly the provider emission this order opened, once.
    The provider's own verdict lands in the order's `release` column
    (released / pending / unknown — never a false success); an order that
    opened through the legacy resolve has nothing individual to free and
    stays as it is. A failed release never keeps the order open: the
    playback is already reported stopped, the pending release rides the
    order (§V4.5)."""
    if o.release != "active":
        return
    provider = str((flow or {}).get("provider") or "")
    pid = str((flow or {}).get("playback_id") or "")
    if not provider or not pid:
        return                               # legacy resolve: nothing to free
    from .plugins import registry
    try:
        verdict = await registry.release_playback(provider, pid)
    except Exception as e:                   # noqa: BLE001 — the close stands
        log.warning("webplayer: provider release for %s failed (%s)",
                    o.launch_id, e)          # anyway: the verdict is unknown
        verdict = None
    o.release = {"released": "released", "already_released": "released",
                 "pending": "pending"}.get(verdict or "", "unknown")
    db.add(o)
    db.commit()
    log.info("webplayer: order %s provider release: %s", o.launch_id, o.release)


async def fail_order(db: Session, launch_id: str, reason: str) -> None:
    """Terminal error with a sanitized reason (used when the flow itself
    fails — resolve dead, provider gone). The page may still be sitting on
    the screen holding the panel (a failed resolve shows its error and
    never closes itself), so a best-effort scoped stop frees it; the add-on
    answers an honest no-op when there is no session to close."""
    o = db.get(WebLaunch, launch_id)
    if not o or o.state in webplayer.TERMINAL_STATES:
        return
    o.state = "error"
    o.error = str(reason)[:200]
    db.add(o)
    db.commit()
    webplayer.close_order_session(db, o, "stopped")
    player = db.get(Player, o.player_id)
    if player:
        try:
            await webplayer.send_stop(player, launch_id)
        except Exception as e:               # noqa: BLE001 — VA's side is
            log.warning("webplayer: fail cleanup for %s failed (%s)",  #
                        launch_id, e)        # already terminal anyway
    await release_provider(db, o, _flow(db, launch_id))
    drop_flow(db, launch_id)


# --- remote controls on the current instance (V5) ------------------------------
#
# Seek and track changes reach the browser scoped to one order, exactly like
# pause/resume/stop reach the screen — but the add-on's door (0.2.0) only
# knows play/pause/resume/stop, so these ride through the order's own flow:
# the user queues a command on the live order, the claimed page picks it up
# (POST controls) and applies it with Shaka on the SAME instance — no stop,
# no relaunch, no second seat. A seek on live content caps to the DVR window
# the relay probed; the page caps again to the window Shaka actually sees, and
# the session position follows the REPORTED position, never the requested one.

_CMD_STATES = ("loading", "playing", "paused")
_LANG_RE = re.compile(r"^[a-zA-Z]{1,8}(-[a-zA-Z0-9]{1,8}){0,2}$")


def _control_ready(db: Session, launch_id: str) -> tuple[WebLaunch, dict]:
    """The order a control may be queued on: live, claimed (the flow exists)
    and not closing. Unknown 404; terminal or not-ready 409 — the command
    never rides to a screen that cannot hear it."""
    o = _live(db, launch_id)
    if o.state in webplayer.TERMINAL_STATES:
        raise HTTPException(409, "this launch is no longer active")
    if o.state not in _CMD_STATES:
        raise HTTPException(409, "the launch is not ready for controls "
                                 f"({o.state})")
    flow = _flow(db, launch_id)
    if flow is None:
        raise HTTPException(409, "this launch has no claimed screen yet")
    return o, flow


def _push_cmd(db: Session, flow: dict, kind: str, payload: dict) -> dict:
    """Queue one control command on the flow: last write wins per kind (a
    newer seek replaces the pending one — only the latest is ever what the
    viewer asked for), each carrying a monotonic id the page tracks."""
    seq = int(flow.get("cmd_seq") or 0) + 1
    flow["cmd_seq"] = seq
    cmd = {"id": seq, "kind": kind, **payload}
    cmds = flow.get("cmds") or {}
    cmds[kind] = cmd
    flow["cmds"] = cmds
    return cmd


def _track_value(v, kind: str) -> str | None:
    """A track choice in the shape the relay already speaks: an index in the
    announced list («0», «1»…), a language tag («es», «en-US»…) or the
    explicit «none» (subtitles off). Garbage is refused, never guessed."""
    v = str(v or "").strip()
    if not v:
        return None
    if v.lower() == "none":
        if kind != "subs":
            raise HTTPException(400, "«none» only turns the subtitles off")
        return "none"
    if v.isdigit() or _LANG_RE.match(v):
        return v
    raise HTTPException(400, f"unusable {kind} track choice: {v!r}")


def queue_seek(db: Session, launch_id: str, position) -> dict:
    """Queue a seek (seconds) on the order's live page. VOD caps to the
    item's duration; live content caps to the DVR window the relay probed —
    you cannot go back further than what the stream keeps."""
    o, flow = _control_ready(db, launch_id)
    desc = flow.get("desc") or {}
    try:
        pos = max(0, int(position))
    except (TypeError, ValueError):
        raise HTTPException(400, "position must be a number") from None
    dvr = int(desc.get("dvr_seconds") or 0)
    dur = int(desc.get("duration") or 0)
    if dvr:
        pos = min(pos, dvr)              # live: the window is the ceiling
    elif dur:
        pos = min(pos, dur)
    cmd = _push_cmd(db, flow, "seek", {"position": pos})
    _flow_put(db, launch_id, flow)
    log.info("webplayer: order %s queued seek to %s s", launch_id, pos)
    return {"ok": True, "launch_id": launch_id, "queued": cmd}


def queue_tracks(db: Session, launch_id: str, audio: str = "",
                 subs: str = "") -> dict:
    """Queue an audio/subtitle change (index or language, «none» turns the
    subtitles off) on the order's live page: Shaka's forced selection, the
    same switch the relay performs on an HLS master. The flow remembers the
    choice so the bar can echo what the screen is playing with."""
    o, flow = _control_ready(db, launch_id)
    a = _track_value(audio, "audio")
    s = _track_value(subs, "subs")
    queued = []
    if a:
        queued.append(_push_cmd(db, flow, "audio", {"track": a}))
        flow["audio"] = a
    if s:
        queued.append(_push_cmd(db, flow, "subs", {"track": s}))
        flow["subs"] = s
    if not queued:
        raise HTTPException(400, "no track change in the request")
    _flow_put(db, launch_id, flow)
    log.info("webplayer: order %s queued tracks: %s", launch_id,
             ", ".join(c["kind"] + "=" + c["track"] for c in queued))
    return {"ok": True, "launch_id": launch_id, "queued": queued}


def controls(db: Session, launch_id: str, token: str, since=0) -> dict:
    """The page's control poll: the commands queued on the order after `since`
    (the last id the page applied), oldest first. The claim token signs the
    poll — only the claimed instance is told anything. The close burns the
    flow, so a poll that arrives after the order died is refused with its
    dead credential: an honest no-op the page swallows."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    o = _live(db, launch_id)
    flow = _flow(db, launch_id)
    if not _token_ok(o, flow, token):
        raise HTTPException(403, "this screen is not the claimed instance "
                                 "of the launch")
    if o.state in webplayer.TERMINAL_STATES:
        return {"ok": True, "commands": []}
    try:
        since = int(since or 0)
    except (TypeError, ValueError):
        since = 0
    cmds = [c for c in (flow.get("cmds") or {}).values()
            if int(c["id"]) > since]
    cmds.sort(key=lambda c: c["id"])
    return {"ok": True, "commands": cmds}


# --- end and the EME proof ----------------------------------------------------

async def end(db: Session, launch_id: str, token: str = "",
              user_id: int | None = None) -> dict:
    """Idempotent close (§V4.5): the screen asks for it (its claim token) or
    the order's user does. A terminal order is an honest no-op — nothing to
    authorize, nothing to close. finish() is the centralized close."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    o = _live(db, launch_id)
    if o.state in webplayer.TERMINAL_STATES:
        return {"ok": True, "launch_id": launch_id, "state": o.state}
    if user_id is not None:
        if o.user_id != user_id:
            raise HTTPException(403, "only the user who ordered this launch "
                                     "can end it")
    else:
        flow = _flow(db, launch_id)
        if not _token_ok(o, flow, token):
            raise HTTPException(403, "this screen is not the claimed "
                                     "instance of the launch")
    out = await webplayer.finish(db, launch_id, reason="screen")
    drop_flow(db, launch_id)
    return out


def eme_test(db: Session, launch_id: str, token: str, key_systems) -> dict:
    """Seal the Widevine proof (V3's signal 3) from a REAL launch: the page
    played protected content with that key system on this very Echo, so VA
    records it (webplayer_status.record_eme_test) and the Show becomes
    honestly `ready` with announced key_systems. Garbage in, nothing out:
    only sane key-system strings are ever recorded."""
    if not config.WEBPLAYER_ENABLED:
        raise HTTPException(404)
    o = _live(db, launch_id)
    flow = _flow(db, launch_id)
    if not _token_ok(o, flow, token):
        raise HTTPException(403, "this screen is not the claimed "
                                 "instance of the launch")
    if o.state not in ("loading", "playing", "paused"):
        raise HTTPException(409, f"the launch is not playing ({o.state})")
    systems: list[str] = []
    for k in (key_systems or []):
        k = str(k or "").strip()
        if not k or len(k) > 64 or not all(
                c.isalnum() or c in "._-" for c in k):
            continue
        if k not in systems:
            systems.append(k)
        if len(systems) >= 8:
            break
    if not systems:
        raise HTTPException(400, "no usable key system in the report")
    webplayer_status.record_eme_test(db, o.player_id, systems)
    log.info("webplayer: EME proof sealed for player %s: %s",
             o.player_id, ", ".join(systems))
    return {"ok": True, "recorded": systems}