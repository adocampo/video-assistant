"""Route A: navigate orders — the provider hands playback to the device's
own browser (the Netflix road). The order is born with a clean https handoff
URL and a browser profile; the claimed page receives a `navigate`
description — NO resolve, NO emission, NO heartbeat — and the sweeper closes
the order when the add-on's `showing` sensor goes off (the screen closed the
browser: movie over, physical stop, provider exit). An unknown sensor never
closes anything: the long handoff deadline is that order's backstop."""
import json
from datetime import timedelta

import pytest
from sqlmodel import Session, delete

from vass import config, playback as PB, webplayer as WP, webplayer_flow as WF
from vass import webplayer_status as WS
from vass.db import KV, PlaybackSession, Player, WebLaunch, engine, utcnow

WATCH = "https://www.netflix.com/watch/80057281"
REQ = {"key_system": "com.widevine.alpha", "navigate": WATCH,
       "profile": "netflix"}
RESOLVE = {
    "url": "https://vod.example.com/movies/1/manifest.mpd",
    "license_url": "https://lic.example.com/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {}, "title": "Stranger Things", "duration": 3600,
}
TARGET = {"kind": "plugin", "provider": "netflix_series",
          "ref": "nf:80057281", "title": "Stranger Things"}
SHOW_CFG = {"play_service": "esphome.cocina_play_video",
            "stop_service": "esphome.cocina_stop_video",
            "webplayer": True}
SHOWING = "binary_sensor.cocina_cocina_web_player_showing"


# --- fixtures -----------------------------------------------------------------

@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def show(db):
    p = Player(name="Cocina", kind="techo5", config_json=json.dumps(SHOW_CFG))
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
    """HA faked: commands captured; `showing` answers through `ha.states`
    (a list the test owns — empty means the sensor was never published)."""
    from vass import ha as ha_mod
    calls: list = []
    box = {"calls": calls, "states": []}

    async def call_service(url, token, domain, service, data=None):
        calls.append((domain, service, dict(data or {})))

    async def get_states(url, token):
        return list(box["states"])

    async def get_services(url, token):
        return {}

    monkeypatch.setattr(ha_mod, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha_mod, "ha_token", lambda: "tok")
    monkeypatch.setattr(ha_mod, "call_service", call_service)
    monkeypatch.setattr(ha_mod, "get_states", get_states)
    monkeypatch.setattr(ha_mod, "get_services", get_services)
    # the snapshot cache is module state: start every test cold
    WS._raw.update({"states": None, "services": None, "refreshed_at": None,
                    "ha_ok": False, "error": ""})
    return box


@pytest.fixture()
def origin(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "https://va.example.org")
    monkeypatch.setattr(config, "PUBLIC_URL", "")


@pytest.fixture()
def provider(monkeypatch):
    """The route-A declarer: requirements carry the handoff; resolve counts
    opens and must NEVER be called on the navigate road."""
    import vass.plugins as VP

    class Reg:
        def __init__(self):
            self.opens = 0
            self.verdict = REQ

        async def playback_requirements(self, provider, ref):
            return dict(self.verdict)

        async def resolve(self, provider, ref):
            self.opens += 1
            return dict(RESOLVE)

        async def open_playback(self, provider, ref, playback_id):
            self.opens += 1
            return dict(RESOLVE)

        async def release_playback(self, provider, playback_id):
            return "released"

    reg = Reg()
    monkeypatch.setattr(VP, "registry", reg)
    return reg


async def _handed_over(db, show):
    """A navigate order already claimed and started: the browser is on the
    provider's page."""
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-nav")
    lid = out["launch_id"]
    c = WF.claim(db, lid)
    d = await WF.start(db, lid, c["token"])
    return lid, c["token"], d


# --- the order is born a handoff ----------------------------------------------

@pytest.mark.asyncio
async def test_play_routes_the_navigate_declaration(db, show, ha, origin,
                                                    provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-nav1")
    o = db.get(WebLaunch, out["launch_id"])
    assert o.navigate == WATCH and o.profile == "netflix"
    # the receipt to Firefox never leaks the handoff: same shape as always
    assert out["via"] == "webplayer" and "navigate" not in out
    # the add-on was commanded with the launch URL AND the profile to wake in
    play = [c for c in ha["calls"] if c[2].get("command") == "play"]
    assert play and json.loads(play[0][2]["args"])["provider"] == "netflix"
    assert json.loads(play[0][2]["args"])["url"].startswith(
        "https://va.example.org/player/r/")


@pytest.mark.asyncio
async def test_dirty_navigate_never_rides(db, show, ha, origin, provider):
    """A handoff that is not a clean https URL is dropped whole: the order
    takes the legacy road (resolve) rather than hand the browser anywhere."""
    provider.verdict = {**REQ, "navigate": "http://evil.example/x"}
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-nav2")
    o = db.get(WebLaunch, out["launch_id"])
    assert o.navigate == "" and o.profile == ""
    c = WF.claim(db, out["launch_id"])
    d = await WF.start(db, out["launch_id"], c["token"])
    assert "navigate" not in d and d["url"]      # the legacy description
    assert provider.opens == 1


@pytest.mark.asyncio
async def test_start_hands_the_browser_over_without_resolving(db, show, ha,
                                                              origin, provider):
    lid, token, d = await _handed_over(db, show)
    assert d["navigate"] == WATCH
    assert d["title"] == "Stranger Things"
    assert provider.opens == 0                  # no emission, nothing to release
    o = db.get(WebLaunch, lid)
    assert o.state == "playing"
    assert o.release == "not_opened"
    assert o.expires_at > utcnow() + timedelta(seconds=WP.NAVIGATE_LIVE_S - 60)
    assert o.session_id                         # the history sees the handoff
    s = db.get(PlaybackSession, o.session_id)
    assert s.state == "playing" and s.stream_url == ""


@pytest.mark.asyncio
async def test_start_is_idempotent_on_the_handoff(db, show, ha, origin,
                                                  provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-nav3")
    lid = out["launch_id"]
    c = WF.claim(db, lid)
    a = await WF.start(db, lid, c["token"])
    b = await WF.start(db, lid, c["token"])
    assert a["navigate"] == b["navigate"] == WATCH
    assert provider.opens == 0


# --- the sweeper owns the handoff's end ---------------------------------------

@pytest.mark.asyncio
async def test_sweeper_closes_when_the_screen_closed(db, show, ha, origin,
                                                     provider):
    lid, _, _ = await _handed_over(db, show)
    o = db.get(WebLaunch, lid)
    o.created_at = utcnow() - timedelta(seconds=120)   # past the grace
    db.add(o)
    db.commit()
    ha["states"] = [{"entity_id": SHOWING, "state": "off"}]
    n = await WP.sweep_expired(db)
    assert n >= 1
    db.refresh(o)
    assert o.state == "stopped"
    s = db.get(PlaybackSession, o.session_id)
    assert s.state == "stopped"


@pytest.mark.asyncio
async def test_sweeper_keeps_a_live_handoff(db, show, ha, origin, provider):
    lid, _, _ = await _handed_over(db, show)
    o = db.get(WebLaunch, lid)
    o.created_at = utcnow() - timedelta(seconds=120)
    db.add(o)
    db.commit()
    ha["states"] = [{"entity_id": SHOWING, "state": "on"}]
    await WP.sweep_expired(db)
    db.refresh(o)
    assert o.state == "playing"                 # the screen still shows it


@pytest.mark.asyncio
async def test_sweeper_never_closes_on_unknown(db, show, ha, origin, provider):
    """No sensor (HA down, ancient add-on): unknown is not false — the long
    deadline is the backstop, the sweeper does nothing."""
    lid, _, _ = await _handed_over(db, show)
    o = db.get(WebLaunch, lid)
    o.created_at = utcnow() - timedelta(seconds=120)
    db.add(o)
    db.commit()
    ha["states"] = []
    await WP.sweep_expired(db)
    db.refresh(o)
    assert o.state == "playing"


@pytest.mark.asyncio
async def test_stop_closes_a_handoff_like_any_order(db, show, ha, origin,
                                                    provider):
    lid, _, _ = await _handed_over(db, show)
    out = await WP.finish(db, lid)
    assert out["state"] == "stopped"
    stop = [c for c in ha["calls"] if c[2].get("command") == "stop"]
    assert stop and json.loads(stop[0][2]["args"])["launch_id"] == lid
