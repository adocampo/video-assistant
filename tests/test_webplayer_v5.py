"""V5: reliable close and real controls on the webplayer.

Three fronts, all against the faked HA and the counting provider (no network,
no devices):

(a) THE PERIODIC SWEEPER. Expiry was lazy — `sweep` only ran on the flow API's
    own calls, so an order whose deadline passed with nobody calling stayed
    `playing` forever, holding its destination AND its provider seat (the live
    finding of 23-12). `sweep_expired` is the timer: it closes what the
    deadlines promise with the full close (scoped stop + session + provider
    release + flow burn), never replays, and concurrent sweeps never close the
    same order twice.

(b) THE REAL POSITION. The heartbeat carries the video's current position and
    the backend stores what is REPORTED — a beat without one never rewrites
    the last real position (the old default of 0 zeroed the session clock).

(c) SEEK AND TRACKS on the current instance, scoped to the order: the commands
    ride to the page (no relaunch, no second seat), live seeks cap to the DVR
    window the relay probed, and the start response announces the tracks the
    relay probed so the bar can offer them. The command shape is asserted
    EXACTLY (the launchId-vs-launch_id lesson: no mock invents the shape).
"""
import asyncio
import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete, select

from vass import config, playback as PB, webplayer as WP, webplayer_flow as WF
from vass.db import (KV, PlaybackSession, Player, WebLaunch, engine, utcnow)

DRM = {"key_system": "com.widevine.alpha", "individual_release": True}
RESOLVE = {
    "url": "https://vod.example.com/movies/1/manifest.mpd",
    "license_url": "https://lic.example.com/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {}, "title": "La luz", "duration": 3600,
}
HLS_RESOLVE = {
    "url": "https://live.example.com/ch1/master.m3u8",
    "license_url": "https://lic.example.com/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {}, "title": "Directo", "duration": 0,
}
HLS_PROBE = {"tracks": {"audio": [{"name": "Español", "lang": "es",
                                   "default": True, "uri": True, "index": 0}],
                        "subs": [{"name": "Sub", "lang": "es",
                                  "default": False, "uri": True, "index": 0}]},
             "dvr": 600, "vod": False}
TARGET = {"kind": "plugin", "provider": "movi", "ref": "vod:1",
          "title": "La luz"}
SHOW_CFG = {"play_service": "esphome.despacho_play_video",
            "stop_service": "esphome.despacho_stop_video",
            "pause_service": "esphome.despacho_pause_video",
            "resume_service": "esphome.despacho_resume_video",
            "webplayer": True}


# --- fixtures (same stage as test_webplayer_flow) ------------------------------

@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def show(db):
    p = Player(name="Despacho", kind="techo5", config_json=json.dumps(SHOW_CFG))
    db.add(p)
    db.commit()
    db.refresh(p)
    yield p
    db.exec(delete(KV).where(KV.key.like("webplayer:flow:%")))
    db.exec(delete(WebLaunch).where(WebLaunch.player_id == p.id))
    db.exec(delete(PlaybackSession).where(PlaybackSession.player_id == p.id))
    db.delete(p)
    db.commit()


@pytest.fixture()
def ha(monkeypatch):
    from vass import ha as ha_mod
    calls: list = []

    async def call_service(url, token, domain, service, data=None):
        calls.append((domain, service, dict(data or {})))

    async def get_states(url, token):
        return []

    monkeypatch.setattr(ha_mod, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha_mod, "ha_token", lambda: "tok")
    monkeypatch.setattr(ha_mod, "call_service", call_service)
    monkeypatch.setattr(ha_mod, "get_states", get_states)
    return calls


@pytest.fixture()
def origin(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "https://va.example.org")
    monkeypatch.setattr(config, "PUBLIC_URL", "")


@pytest.fixture()
def provider(monkeypatch):
    import vass.plugins as VP

    class Reg:
        def __init__(self):
            self.opens = 0
            self.releases = []
            self.last_pid = ""
            self.hls = False               # serve the live HLS resolve instead

        async def playback_requirements(self, provider, ref):
            return dict(DRM)

        def _res(self):
            return dict(HLS_RESOLVE if self.hls else RESOLVE)

        async def resolve(self, provider, ref):
            self.opens += 1
            return self._res()

        async def open_playback(self, provider, ref, playback_id):
            self.opens += 1
            self.last_pid = playback_id
            return self._res()

        async def release_playback(self, provider, playback_id):
            self.releases.append(playback_id)
            return "released"

    reg = Reg()
    monkeypatch.setattr(VP, "registry", reg)
    return reg


async def _playing(db, show, provider, position=10):
    """A live order that reached its first frames: session open, provider
    emission bound, beats arriving."""
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-v5")
    lid = out["launch_id"]
    token = WF.claim(db, lid)["token"]
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": position, "duration": 3600})
    return lid, token


def _stops(ha):
    return [c for c in ha if c[2].get("command") == "stop"]


def _expire(db, lid, seconds=1):
    o = db.get(WebLaunch, lid)
    o.expires_at = utcnow() - timedelta(seconds=seconds)
    db.add(o)
    db.commit()
    return o


# --- (a) the periodic sweeper ---------------------------------------------------

@pytest.mark.asyncio
async def test_expired_order_dies_without_any_api_call(db, show, ha, origin,
                                                       provider):
    # the 23-12 finding, fixed: the page stopped reporting, the deadline
    # passed, NOBODY called the API — the sweeper alone must retire the order
    # with the full close: scoped stop, session stopped, provider freed.
    lid, token = await _playing(db, show, provider)
    pid = provider.last_pid
    o = db.get(WebLaunch, lid)
    sess_id = o.session_id
    assert o.state == "playing" and o.release == "active"
    plays_before = len([c for c in ha if c[2].get("command") == "play"])
    _expire(db, lid)
    assert await WP.sweep_expired(db) == 1
    db.refresh(o)
    assert o.state == "error" and o.error == "expired"
    assert o.release == "released"
    s = db.get(PlaybackSession, sess_id)
    assert s.state == "stopped"
    assert provider.releases == [pid]          # exactly the emission opened
    stops = _stops(ha)
    assert len(stops) == 1                     # one scoped stop, best effort
    assert json.loads(stops[0][2]["args"]) == {"launch_id": lid}
    # never replayed: the only play on the wire is the launch that started it
    assert len([c for c in ha if c[2].get("command") == "play"]) == plays_before
    assert db.get(KV, f"webplayer:flow:{lid}") is None           # burned


@pytest.mark.asyncio
async def test_sweeping_twice_never_closes_twice(db, show, ha, origin,
                                                 provider):
    lid, token = await _playing(db, show, provider)
    pid = provider.last_pid
    _expire(db, lid)
    assert await WP.sweep_expired(db) == 1
    assert await WP.sweep_expired(db) == 0     # nothing live anymore
    assert provider.releases == [pid]          # one release, not two
    assert len(_stops(ha)) == 1                # one stop, not two


@pytest.mark.asyncio
async def test_the_expiry_claim_admits_one_closer(db, show, ha, origin,
                                                  provider):
    # the claim primitive: the conditional UPDATE admits exactly one closer —
    # a second one finds the order already claimed and must not close it again
    lid, token = await _playing(db, show, provider)
    _expire(db, lid)
    assert WP._claim_expired(db, lid) is True
    assert WP._claim_expired(db, lid) is False


@pytest.mark.asyncio
async def test_concurrent_sweeps_close_once(db, show, ha, origin, provider):
    # two sweeper passes racing on the same expired order: between them, one
    # close — one scoped stop, one provider release (the flow claim is the
    # ownership token of the close, so the emission is freed exactly once)
    lid, token = await _playing(db, show, provider)
    pid = provider.last_pid
    _expire(db, lid)
    with Session(engine) as a, Session(engine) as b:
        async with asyncio.TaskGroup() as tg:
            t1 = tg.create_task(WP.sweep_expired(a))
            t2 = tg.create_task(WP.sweep_expired(b))
    assert t1.result() + t2.result() == 1
    assert provider.releases == [pid]
    assert len(_stops(ha)) == 1


@pytest.mark.asyncio
async def test_a_live_order_is_never_touched(db, show, ha, origin, provider):
    lid, token = await _playing(db, show, provider)
    assert await WP.sweep_expired(db) == 0
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "playing" and o.release == "active"
    assert provider.releases == []
    assert _stops(ha) == []


@pytest.mark.asyncio
async def test_lazy_sweep_leftovers_get_their_seat_freed(db, show, ha, origin,
                                                         provider):
    # the lazy sweep is sync: it marks the order expired and closes the
    # session, but cannot stop the page nor free the provider seat. The
    # sweeper completes what it started — exactly once.
    lid, token = await _playing(db, show, provider)
    pid = provider.last_pid
    _expire(db, lid)
    assert WP.sweep(db, show.id) == 1          # the lazy path runs first
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "error" and o.release == "active"
    assert provider.releases == []
    assert await WP.sweep_expired(db) == 1     # the sweeper completes it
    db.refresh(o)
    assert o.release == "released"
    assert provider.releases == [pid]
    assert len(_stops(ha)) == 1
    # and it never repeats: the flow burn marked the close done
    assert await WP.sweep_expired(db) == 0
    assert provider.releases == [pid]


@pytest.mark.asyncio
async def test_an_order_that_never_started_expires_clean(db, show, ha, origin,
                                                         provider):
    # opening orders (no emission opened) die the same honest death: nothing
    # to release, but the reservation frees itself and the screen gets its
    # scoped stop in case the page was already on the panel.
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-v5-open")
    lid = out["launch_id"]
    _expire(db, lid)
    assert await WP.sweep_expired(db) == 1
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "error" and o.error == "expired"
    assert o.release == "not_opened"
    assert provider.releases == []
    assert len(_stops(ha)) == 1


# --- (b) the real position -------------------------------------------------------

@pytest.mark.asyncio
async def test_a_beat_without_position_keeps_the_last_one(db, show, ha, origin,
                                                          provider):
    # V5: the heartbeat carries the CURRENT position; and a beat that carries
    # none never rewrites the last real one (the old default of 0 zeroed the
    # session clock — position_s was always 0).
    lid, token = await _playing(db, show, provider, position=50)
    o = db.get(WebLaunch, lid)
    s = db.get(PlaybackSession, o.session_id)
    assert s.position_s == 50
    await WF.events(db, lid, token, {"state": "playing", "seq": 2})  # no position
    db.refresh(s)
    assert s.position_s == 50                  # kept, not zeroed
    await WF.events(db, lid, token, {"state": "playing", "seq": 3,
                                      "position": 80})
    db.refresh(s)
    assert s.position_s == 80                  # the reported position wins


@pytest.mark.asyncio
async def test_a_pending_seek_never_fakes_the_position(db, show, ha, origin,
                                                       provider):
    # with a seek queued, the session position is what the page REPORTS, not
    # what the user asked for: the request rides, the truth arrives with the
    # next beat.
    lid, token = await _playing(db, show, provider, position=10)
    o = db.get(WebLaunch, lid)
    s = db.get(PlaybackSession, o.session_id)
    await PB.seek(db, None, show.id, 1200, launch_id=lid)
    db.refresh(s)
    assert s.position_s == 10                  # the request changed nothing
    await WF.events(db, lid, token, {"state": "playing", "seq": 2,
                                      "position": 1198})
    db.refresh(s)
    assert s.position_s == 1198                # the page's report is the clock


# --- (c) seek and tracks, scoped to the order -------------------------------------

@pytest.mark.asyncio
async def test_seek_scoping_mirrors_stop(db, show, ha, origin, provider):
    lid, token = await _playing(db, show, provider)
    with pytest.raises(HTTPException) as e:
        await PB.seek(db, None, show.id, 60, launch_id="nope")
    assert e.value.status_code == 404          # unknown order
    other = Player(name="Salón", kind="techo5",
                   config_json=json.dumps({"play_service": "esphome.salon_play_video"}))
    db.add(other)
    db.commit()
    try:
        with pytest.raises(HTTPException) as e:
            await PB.seek(db, None, other.id, 60, launch_id=lid)
        assert e.value.status_code == 409      # stale order: another screen
    finally:
        db.delete(other)
        db.commit()


@pytest.mark.asyncio
async def test_seek_caps_to_the_item_duration(db, show, ha, origin, provider):
    lid, token = await _playing(db, show, provider)
    out = await PB.seek(db, None, show.id, 99999, launch_id=lid)
    assert out["queued"] == {"id": 1, "kind": "seek", "position": 3600}


@pytest.mark.asyncio
async def test_live_seek_caps_to_the_dvr_window(db, show, ha, origin,
                                                provider, monkeypatch):
    # the relay's own probe (probe_master) is what VA knows the window from:
    # a live stream's seek can't go back further than the window it keeps,
    # and the start response announces the probed tracks for the bar.
    provider.hls = True

    async def probe(url, headers):
        return dict(HLS_PROBE)

    monkeypatch.setattr(PB, "probe_master", probe)
    out = await PB.play(db, None, 1, show.id,
                        {"kind": "plugin", "provider": "movi", "ref": "live:1",
                         "title": "Directo"}, request_id="r-v5-live")
    lid = out["launch_id"]
    token = WF.claim(db, lid)["token"]
    d = await WF.start(db, lid, token)
    assert d["tracks"] == HLS_PROBE["tracks"]  # announced to the page
    assert d["dvr_seconds"] == 600
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 30})
    out = await PB.seek(db, None, show.id, 99999, launch_id=lid)
    assert out["queued"] == {"id": 1, "kind": "seek", "position": 600}
    # the bar reads the announced tracks through now_playing (same shape as
    # a relayed stream: the popup needs no new knowledge)
    np = await PB.now_playing(db)
    e = next(x for x in np if x["id"] == show.id)
    assert e["tracks"] == HLS_PROBE["tracks"]
    assert e["supports_seek"] is True


@pytest.mark.asyncio
async def test_controls_need_the_claim_token_and_track_since(db, show, ha,
                                                            origin, provider):
    lid, token = await _playing(db, show, provider)
    with pytest.raises(HTTPException) as e:
        WF.controls(db, lid, "wrong")
    assert e.value.status_code == 403
    await PB.seek(db, None, show.id, 60, launch_id=lid)
    await PB.seek(db, None, show.id, 90, launch_id=lid)   # last write wins
    r = WF.controls(db, lid, token)
    assert r["commands"] == [{"id": 2, "kind": "seek", "position": 90}]
    assert WF.controls(db, lid, token, since=2)["commands"] == []
    # the close burns the flow: the credential dies with the order, so a
    # late poll is refused — the page stops asking, an honest no-op
    await WF.end(db, lid, token=token)
    with pytest.raises(HTTPException) as e:
        WF.controls(db, lid, token)
    assert e.value.status_code == 403


@pytest.mark.asyncio
async def test_track_change_queues_scoped_commands(db, show, ha, origin,
                                                   provider):
    lid, token = await _playing(db, show, provider)
    out = await PB.set_tracks(db, show.id, audio="es", subs="none",
                              launch_id=lid)
    assert out["queued"] == [{"id": 1, "kind": "audio", "track": "es"},
                             {"id": 2, "kind": "subs", "track": "none"}]
    r = WF.controls(db, lid, token)
    assert r["commands"] == [{"id": 1, "kind": "audio", "track": "es"},
                             {"id": 2, "kind": "subs", "track": "none"}]
    # the choice is remembered and echoed through now_playing (the bar shows
    # what the screen is playing with, like the relay does)
    np = await PB.now_playing(db)
    e = next(x for x in np if x["id"] == show.id)
    assert e["audio"] == "es" and e["subs"] == "none"


@pytest.mark.asyncio
async def test_track_choices_are_validated(db, show, ha, origin, provider):
    lid, token = await _playing(db, show, provider)
    for bad in ("", "  "):
        with pytest.raises(HTTPException) as e:
            await PB.set_tracks(db, show.id, audio=bad, subs=bad,
                                launch_id=lid)
    with pytest.raises(HTTPException) as e:
        await PB.set_tracks(db, show.id, launch_id=lid)      # nothing to do
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        await PB.set_tracks(db, show.id, audio="<script>", launch_id=lid)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        await PB.set_tracks(db, show.id, subs="none", audio="none",
                            launch_id=lid)                    # audio has no off
    assert e.value.status_code == 400
    assert WF.controls(db, lid, token)["commands"] == []      # nothing queued


@pytest.mark.asyncio
async def test_controls_need_a_live_order(db, show, ha, origin, provider):
    # an order that never got claimed has no screen to command; a terminal
    # one is refused too — the command never rides to a dead screen.
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-v5-noc")
    lid = out["launch_id"]
    with pytest.raises(HTTPException) as e:
        await PB.seek(db, None, show.id, 60, launch_id=lid)
    assert e.value.status_code == 409          # no claimed screen
    WF.claim(db, lid)
    await WP.finish(db, lid)
    with pytest.raises(HTTPException) as e:
        await PB.seek(db, None, show.id, 60, launch_id=lid)
    assert e.value.status_code == 409          # terminal
