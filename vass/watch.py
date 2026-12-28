"""Watch state: what has been watched, what half-way, and where to leave it.

Two paths feed the progress:

- **Web player**: the SPA sends the <video>'s exact position every 15 s
  (POST /api/watch), also on pause and on stop.
- **Dumb devices (Show, generic media_players)**: nobody asks the device
  where it's at — this job accumulates clock while the state sensor says
  "playing" (the same clock now_playing uses for the bar) and persists it
  every 20 s, with the browser closed.

When it reaches the end (or is marked by hand) the item is "watched"; if it
stopped half-way, the resume point waits for the next attempt, on whichever
device: the state is per user, not per player.
"""
import asyncio
import json
import logging
import threading
import time

import anyio
from sqlmodel import Session, select

from . import config, ha, players, plex
from .db import Library, PlaybackSession, Player, WatchState, engine, utcnow

log = logging.getLogger("vass.watch")

_INTERVAL = 20          # s between estimates for external players
_prog_last: dict[str, tuple[float, int]] = {}   # item → (mono, position) last progress to Plex
_END_SLACK = 90         # within these seconds of the end → watched


def item_key_of(target: dict) -> str:
    """Stable signs of the target for watching ('' if not applicable: live
    TV, which doesn't resume)."""
    k = target.get("kind")
    if k == "plex":
        return f"plex:{target.get('lib_id')}:{target.get('rating_key')}"
    if k == "darrvod":
        # Dispatcharr VOD hangs off a virtual library (it's one more
        # Library): watching lives under plex:{lib}:{id}, the same key with
        # which the card resumes and marks watched — if play wrote another
        # one, the «Continue watching» row would never learn what was
        # watched in VOD
        if target.get("lib_id") and target.get("rating_key"):
            return f"plex:{target['lib_id']}:{target['rating_key']}"
    if k == "file":
        return f"file:{target.get('src_id')}:{target.get('path')}"
    if k == "plugin":
        # what was watched HERE in a plugin (a YouTube video through va-yt)
        # lives under plugin:{provider}:{ref}: VA's own ledger, independent of
        # whatever the provider marks on its side. The ref is opaque but never
        # empty — without either half there's nothing to key.
        prov = str(target.get("provider") or "")
        ref = str(target.get("ref") or "")
        if prov and ref:
            return f"{PLUGIN_PREFIX}{prov}:{ref}"
    return ""


# ---- the plugin ledger: VA's own progress, dual source with the provider ----

PLUGIN_PREFIX = "plugin:"


def plugin_key(provider: str, ref: str) -> str:
    return f"{PLUGIN_PREFIX}{provider}:{ref}"


def plugin_key_parts(item_key: str) -> tuple[str, str] | None:
    """plugin:{provider}:{ref} → (provider, ref); None for any other key.
    The ref keeps its own colons (yt:VIDEOID): the provider is the second
    field, the ref is everything after it."""
    if not (item_key or "").startswith(PLUGIN_PREFIX):
        return None
    rest = item_key[len(PLUGIN_PREFIX):]
    provider, _, ref = rest.partition(":")
    return (provider, ref) if provider and ref else None


def merged_progress(row: WatchState | None, ann_pct=0, ann_sec=0,
                    dur: int = 0) -> tuple[int | None, int | None]:
    """The dual source of a plugin item: what the provider announced at load
    (progress_pct / resume_seconds — YouTube's own marks) vs. what VASS
    recorded HERE (the live ledger: web heartbeats, device estimation). The
    larger of the two wins — that's the owner's pact: watching here counts
    even while the provider hasn't marked a thing, and the provider's truth
    counts for what was watched out there.

    Returns (progress_pct 0..100 | None, resume_seconds | None); both None
    means nothing to say (no bar, play from zero). A row completed HERE
    answers (None, 0): watched is watched — no bar, no resume, even while
    the provider still lists the row half-watched."""
    dur = int(dur or 0)
    if row and row.duration_s and not dur:
        dur = int(row.duration_s)
    if row and row.completed:
        return None, 0
    loc = int(row.position_s or 0) if row else 0
    try:
        ann_sec = max(0, int(ann_sec or 0))
    except (TypeError, ValueError):
        ann_sec = 0
    try:
        ann_pct = int(ann_pct or 0)
    except (TypeError, ValueError):
        ann_pct = 0
    ann_pct = max(0, min(100, ann_pct))
    # the announced percent becomes seconds when the duration is known (the
    # same account YouTube makes when it resumes: pct × duración)
    if not ann_sec and ann_pct and dur > 0:
        ann_sec = round(dur * ann_pct / 100)
    sec = max(loc, ann_sec)
    pct: int | None = None
    if dur > 0:
        pct = max(0, min(100, round(sec * 100 / dur)))
    elif ann_pct:
        pct = ann_pct          # no duration anywhere: the percent stands alone
    if not pct and not sec:
        return None, None
    return pct, sec


def graft_item_progress(db: Session, user_id: int | None, key: str,
                        it: dict) -> None:
    """One item/card comes back with the merged truth written over the plain
    announcement: progress_pct and resume_seconds carry the larger of the
    provider's mark and VA's ledger (see merged_progress). A completed row
    erases both: nothing to resume from a video finished here. Without a
    user there's no ledger to consult: the plain announcement stands."""
    if user_id is None:
        return
    dur = int(it.get("duration") or 0) or int(it.get("duration_ms") or 0) // 1000
    pct, sec = merged_progress(db.get(WatchState, (user_id, key)),
                               it.get("progress_pct"),
                               it.get("resume_seconds"), dur)
    if pct is None and sec is None:
        return
    if pct is None:
        it.pop("progress_pct", None)
    else:
        it["progress_pct"] = pct
    if sec:
        it["resume_seconds"] = int(sec)
    else:
        it.pop("resume_seconds", None)


def graft_progress(db: Session, user_id: int | None, provider: str,
                   items: list) -> None:
    """Section items in bulk: every row with a ref gets the merged progress
    under plugin:{provider}:{ref}. Rows the plugin already announced (its own
    resume marks) pass through the same merge — a video further along HERE
    paints the bar further along, and one finished HERE loses the bar."""
    for it in items or []:
        if isinstance(it, dict) and it.get("ref"):
            graft_item_progress(db, user_id,
                                plugin_key(provider, str(it["ref"])), it)


def kind_for(db: Session, item_key: str) -> str:
    """movie | episode from the signs (plex: its library's kind; loose
    file: movie unless better evidence)."""
    parts = item_key.split(":")
    if parts[0] == "plex" and len(parts) > 1 and parts[1].isdigit():
        lib = db.get(Library, int(parts[1]))
        if lib and lib.kind == "show":
            return "episode"
    return "movie"


def _plex_conn_for(db: Session, lib_id: int) -> tuple[str, str]:
    lib = db.get(Library, lib_id)
    cfg = json.loads(lib.config_json or "{}") if lib else {}
    return cfg.get("base") or "", cfg.get("access_token") or ""


def _plex_sync(db: Session, item_key: str, watched: bool) -> None:
    """Watched HERE propagates to Plex (the library owner's account: the one
    that did the pin, which for now is all of us). Fire-and-forget in a
    thread: if Plex isn't there, VASS's watching goes on living without
    noticing."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_watched(base, tok, cid, parts[2], watched)
            log.info("plex: %s → %s", parts[2], "watched" if watched else "unwatched")
        except Exception as e:      # noqa: BLE001
            log.debug("plex sync %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def _plex_sync_many(db: Session, item_keys: list[str], watched: bool) -> None:
    """The same but in bulk (mark season/series): a single thread going
    episode by episode, not a thread per episode — marking «Los Simpson»
    can't release 774 threads."""
    from .routers.plex import client_id
    cid = client_id()
    jobs = []
    for ik in item_keys:
        parts = ik.split(":", 2)
        if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
            continue
        base, tok = _plex_conn_for(db, int(parts[1]))
        if base and tok:
            jobs.append((base, tok, parts[2]))
    if not jobs:
        return

    def work():
        for base, tok, rk in jobs:
            try:
                plex.push_watched(base, tok, cid, rk, watched)
            except Exception as e:  # noqa: BLE001
                log.debug("plex bulk sync %s: %s", rk, e)

    threading.Thread(target=work, daemon=True).start()


def plex_progress(db: Session, item_key: str, position: int, duration: int) -> None:
    """Leaves the «half-way» point in Plex (/:/progress, state=paused): it's
    what feeds its «continue watching», and VASS reads back from there if the
    progress was born outside (another device playing directly in Plex).
    Throttled to one send per minute or when the position advances another
    minute: the web heart calls every 15 s and we're not going to hammer
    Plex like that.
    TODO Jellyfin: POST /Sessions/Playing/Progress (ticks) and read the
    backup from UserData.PlaybackPositionTicks."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    if position < 30 or not duration:
        return
    now = time.monotonic()
    last = _prog_last.get(item_key)
    if last and now - last[0] < 60 and abs(position - last[1]) < 60:
        return
    _prog_last[item_key] = (now, position)
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_progress(base, tok, cid, parts[2], position, duration)
        except Exception as e:      # noqa: BLE001
            log.debug("plex progress %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def plex_watchlist(db: Session, item_key: str, kind: str, add: bool) -> None:
    """VASS favorite ↔ Plex watchlist (the library owner's account).
    Only series and movies (episodes don't go to the watchlist).
    TODO: with Jellyfin, the equivalent is its FavoriteItems (POST/DELETE
    /Users/{userId}/FavoriteItems/{itemId}) when there's a Jellyfin source."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    if kind not in ("show", "movie"):
        return
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_watchlist(base, tok, cid, parts[2], add)
            log.info("plex watchlist: %s %s", parts[2], "added" if add else "removed")
        except Exception as e:      # noqa: BLE001
            log.debug("plex watchlist %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def touch(db: Session, user_id: int, item_key: str, position: int,
          duration: int = 0, title: str = "", kind: str = "",
          completed: bool | None = None, sync: bool = True,
          thumb: str = "") -> None:
    """Log an item's progress (or completion). Auto-consideres it watched as
    it nears the end, and stops considering it if it goes back to the
    beginning. A thumb travels with the heart when the player carries cover
    art (the plugin rows of «Continue watching» paint from the ledger's)."""
    if not item_key:
        return
    row = db.get(WatchState, (user_id, item_key))
    if row is None:
        if not completed and position < 20:
            return                      # just started: doesn't deserve a row
        row = WatchState(user_id=user_id, item_key=item_key,
                         kind=kind or kind_for(db, item_key))
    elif not completed and position <= 0:
        # a zero over an existing row (stop of a Web session without
        # estimation) never overwrites a really stored point: that's what
        # playing from scratch does
        return
    was = row.completed
    if title:
        row.title = title
    if thumb:
        row.thumb = thumb             # a heart without art never erases it
    if kind:
        row.kind = kind
    if duration:
        row.duration_s = int(duration)
    if completed:
        row.completed = True
        if row.duration_s:
            row.position_s = row.duration_s
    else:
        row.position_s = max(0, int(position))
        d = row.duration_s
        if d and (row.position_s >= d - _END_SLACK
                  or row.position_s >= d * 0.92):
            row.completed = True
        elif d and row.position_s < d * 0.9:
            row.completed = False       # went back to the start: unwatched again
    row.updated_at = utcnow()
    db.add(row)
    db.commit()
    # what changed "watched" here, changes out there too
    if sync:
        if row.completed and not was:
            _plex_sync(db, item_key, True)
        elif was and not row.completed:
            _plex_sync(db, item_key, False)
        if not row.completed:
            # the half-way point always travels (internally plex_progress throttles it)
            plex_progress(db, item_key, row.position_s, row.duration_s)


def persist_session(db: Session, s: PlaybackSession, pos: int | None) -> None:
    """Dump a live session's position to the watch state (the estimation job
    and stop() use it)."""
    if not s.item_key or pos is None or pos < 0:
        return
    done = bool(s.duration_s and pos >= s.duration_s - _END_SLACK)
    touch(db, s.user_id, s.item_key, pos, s.duration_s, s.title,
          completed=done or None, thumb=s.thumb)


def mark_unwatched(db: Session, user_id: int, item_key: str,
                   kind: str = "", title: str = "", sync: bool = True) -> None:
    """Unmark by hand. Careful: we don't delete the row, we write an
    EXPRESS "unwatched" (to zero) — otherwise, on Plex items, Plex's
    viewCount would paint the watched again and the button would never
    learn we sent the contrary."""
    if not item_key:
        return
    row = db.get(WatchState, (user_id, item_key))
    if row is None:
        row = WatchState(user_id=user_id, item_key=item_key,
                         kind=kind or kind_for(db, item_key))
    if title:
        row.title = title
    if kind:
        row.kind = kind
    row.completed = False
    row.position_s = 0
    row.updated_at = utcnow()
    db.add(row)
    db.commit()
    # the manual unmark also travels to Plex (if it was watched over there, out it goes)
    if sync:
        _plex_sync(db, item_key, False)


def bulk_apply(db: Session, user_id: int, entries: list[dict],
               watched: bool) -> int:
    """Mark watched/unwatched in bulk (season, series, grid selection).
    entries: [{item_key, title, duration, kind}]. The notice to Plex goes
    in a single sequential thread, not one per episode."""
    keys = []
    for e in entries:
        ik = e.get("item_key") or ""
        if not ik:
            continue
        dur = int(e.get("duration") or 0)
        if watched:
            touch(db, user_id, ik, dur, dur, e.get("title") or "",
                  e.get("kind") or "", completed=True, sync=False)
        else:
            mark_unwatched(db, user_id, ik, e.get("kind") or "",
                           e.get("title") or "", sync=False)
        keys.append(ik)
    _plex_sync_many(db, keys, watched)
    return len(keys)


async def tick() -> None:
    """One pass: auto-retry the lives the device rejected, and advance and
    persist the estimated position of live external sessions; close the ones
    the device already dropped (swipe, end, power cut)."""
    from . import autoheal, playback
    if not (ha.ha_url() and ha.ha_token()):
        return
    with Session(engine) as db:
        any_live = db.exec(select(PlaybackSession.id).where(
            PlaybackSession.state == "playing")).first()
        # no item_key filter here: a session without watch identity still
        # owns a screen, and if the sensor only ever closed the identified
        # ones, the rest became zombies that never died (the tick below
        # skips what it must: browser, web-order, sensorless)
    if not any_live:
        return
    try:
        states = await ha.get_states(ha.ha_url(), ha.ha_token())
    except ha.HAError:
        return
    st = {e["entity_id"]: (e.get("state", ""), e.get("attributes") or {},
                           e.get("last_updated") or "")
          for e in states}
    # first the remedy: if the device bounced the live, better relaunch it
    # right here in this same beat than wait for the next one
    try:
        await autoheal.tick(st)
    except Exception:          # noqa: BLE001 — the remedy must never take the clock down
        log.exception("autoheal failed")
    # same rule as autoheal: a drained pool must never freeze the event loop
    live = await anyio.to_thread.run_sync(autoheal._live_playing)
    if not live:
        return
    now = utcnow()
    # sessions born from a live webplayer order belong to the order's
    # telemetry, not to the native sensor (§V4.3): the Show's video_state
    # reads idle while the browser page plays — closing them on a sensor
    # would kill a web session that is working. Their position comes from
    # the page's beats, never from the estimation clock.
    from . import webplayer as webplayer_mod
    from .db import WebLaunch
    with Session(engine) as db:
        web_sessions = {o.session_id for o in db.exec(
            select(WebLaunch).where(
                WebLaunch.state.in_(webplayer_mod.ACTIVE_STATES))).all()
            if o.session_id}
    with Session(engine) as db:
        for s in live:
            if s.id in web_sessions:
                continue
            p = db.get(Player, s.player_id)
            if not p:
                # the device is gone: no sensor will ever speak for this
                # session again — retire it here, not never
                s.state = "stopped"
                db.add(s)
                persist_session(db, s, s.position_s)
                continue
            if p.kind == "browser":
                continue
            cfg = players.config_of(p)
            sensor = cfg.get("state_sensor") or cfg.get("media_player_entity")
            if not sensor:
                continue
            state, attrs = st.get(sensor, ("", {}, ""))[:2]
            if cfg.get("title_sensor"):
                title = st.get(cfg["title_sensor"], ("", {}, ""))[0] or s.title
            else:
                title = attrs.get("media_title") or s.title
            pos = playback._estimate_pos(p.id, state, title)
            if pos is not None and abs(pos - s.position_s) >= 5:
                s.position_s = pos
                db.add(s)
                persist_session(db, s, pos)
            elif (state in ("idle", "off", "unavailable", "unknown", "")
                    and (now - s.started_at).total_seconds() > 60):
                # the device stopped it by itself (or it ended): close the
                # session and if it was at the end, count it as watched
                s.state = "stopped"
                db.add(s)
                persist_session(db, s, s.position_s)
        db.commit()


_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _loop():
    await asyncio.sleep(12)     # with HA and the sessions already up
    while True:
        try:
            await tick()
        except Exception as e:      # noqa: BLE001 — a bad tick doesn't kill the loop
            log.debug("watch tick: %s", e)
        await asyncio.sleep(_INTERVAL)
