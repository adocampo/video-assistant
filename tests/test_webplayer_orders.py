"""V2: webplayer orders — Firefox asks, the Echo opens, VA orchestrates.

The order contract (§5/§11 of the common coordination doc, validated with
the W lane): a protected plugin request to a destination that opted in
becomes a pending order with a public UUID (launch_id), the destination is
reserved (one live order at a time, 409 busy otherwise), the play goes out
through the generic add-on door with args as a JSON string, and Firefox
receives browser:false + via:"webplayer" + launch_id + state:"opening" —
never the media. A failure before the launch is confirmed releases the
reservation and leaves any running playback untouched. Controls (stop,
pause, resume) are scoped to the order's launch_id; finish() is idempotent
and a late one never fires a control. All with HA and providers faked: no
network, no devices, no commercial accounts.
"""
import json
import uuid as uuidlib
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete, select

from vass import config, playback as PB, webplayer as WP
from vass.db import PlaybackSession, Player, WebLaunch, engine, utcnow

DRM = {"key_system": "com.widevine.alpha", "individual_release": True}
RESOLVE = {
    "url": "https://vod.example.com/movies/1/manifest.mpd",
    "license_url": "https://lic.example.com/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {}, "title": "La luz",
}
TARGET = {"kind": "plugin", "provider": "movi", "ref": "vod:1", "title": "La luz"}

SHOW_CFG = {"play_service": "esphome.despacho_play_video",
            "stop_service": "esphome.despacho_stop_video",
            "pause_service": "esphome.despacho_pause_video",
            "resume_service": "esphome.despacho_resume_video",
            "webplayer": True}


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def show(db):
    """A TECHO5 Show that opted in to the webplayer."""
    p = Player(name="Despacho", kind="techo5", config_json=json.dumps(SHOW_CFG))
    db.add(p)
    db.commit()
    db.refresh(p)
    yield p
    # leave no trace: orders and sessions of this player die with it
    db.exec(delete(WebLaunch).where(WebLaunch.player_id == p.id))
    db.exec(delete(PlaybackSession).where(PlaybackSession.player_id == p.id))
    db.delete(p)
    db.commit()


@pytest.fixture()
def ha(monkeypatch):
    """HA faked: every addon_command/media call is captured, states answer
    empty (no entity is «down»)."""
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
    """Flag on + a trusted HTTPS origin (the plain-HTTP PUBLIC_URL never
    qualifies)."""
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "https://va.example.org")
    monkeypatch.setattr(config, "PUBLIC_URL", "")


@pytest.fixture()
def drm_provider(monkeypatch):
    """A simulated provider that DECLARES its DRM side-effect-free (the P
    contract) and resolves it the legacy way."""
    import vass.plugins as VP

    class Reg:
        async def playback_requirements(self, provider, ref):
            return dict(DRM)

        async def resolve(self, provider, ref):
            return dict(RESOLVE)

    monkeypatch.setattr(VP, "registry", Reg())


# --- the trusted origin -------------------------------------------------------

def test_origin_prefers_the_dedicated_https(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "https://va.example.org")
    monkeypatch.setattr(config, "PUBLIC_URL", "http://192.168.1.10:8099")
    assert WP.launch_origin() == "https://va.example.org"


def test_origin_falls_back_to_an_https_public_url(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "")
    monkeypatch.setattr(config, "PUBLIC_URL", "https://va.example.org")
    assert WP.launch_origin() == "https://va.example.org"


def test_origin_never_qualifies_a_plain_http_public_url(monkeypatch):
    # the deployment's VASS_PUBLIC_URL is http://…:8099 — it does not qualify
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "")
    monkeypatch.setattr(config, "PUBLIC_URL", "http://192.168.1.10:8099")
    assert WP.launch_origin() is None


def test_origin_rejects_malformed_values(monkeypatch):
    for bad in ("https://va.example.org/path", "http://va.example.org",
                "https://user@va.example.org", "https://va.example.org/#x",
                "https://va.example.org/?q=1", "not a url", "va.example.org"):
        monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", bad)
        monkeypatch.setattr(config, "PUBLIC_URL", "")
        assert WP.launch_origin() is None, bad


def test_launch_url_is_the_exact_three_segment_path(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "https://va.example.org")
    assert WP.launch_url("abc") == "https://va.example.org/player/r/abc"


def test_launch_url_refuses_without_a_trusted_origin(monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ORIGIN", "")
    monkeypatch.setattr(config, "PUBLIC_URL", "")
    with pytest.raises(HTTPException) as e:
        WP.launch_url("abc")
    assert e.value.status_code == 503


# --- the destination ----------------------------------------------------------

def test_addon_door_is_the_generic_addon_command(show):
    assert WP.addon_door(show) == "esphome.despacho_addon_command"


def test_addon_door_needs_a_play_service(db):
    p = Player(name="sin puerta", kind="techo5", config_json="{}")
    db.add(p)
    db.commit()
    db.refresh(p)
    try:
        with pytest.raises(HTTPException) as e:
            WP.addon_door(p)
        assert e.value.status_code == 400
    finally:
        db.delete(p)
        db.commit()


def test_order_route_needs_flag_kind_and_opt_in(db, show, origin, monkeypatch):
    assert WP.order_route(show) is True
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", False)
    assert WP.order_route(show) is False
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    cfg = json.loads(show.config_json)
    cfg.pop("webplayer")
    show.config_json = json.dumps(cfg)
    db.add(show)
    db.commit()
    assert WP.order_route(show) is False       # off by default
    br = Player(name="Web", kind="browser", config_json="{}")
    db.add(br)
    db.commit()
    db.refresh(br)
    try:
        assert WP.order_route(br) is False     # never a browser
    finally:
        db.delete(br)
        db.commit()


def test_discovery_never_touches_the_opt_in():
    # the per-destination key lives in config_json and is not a _DISC_KEYS
    # key: an HA rename/sweep must not erase it (V3 §1)
    from vass.hadiscover import _DISC_KEYS
    assert "webplayer" not in _DISC_KEYS


# --- classification -----------------------------------------------------------

@pytest.mark.asyncio
async def test_requirements_come_from_the_declaration(monkeypatch):
    import vass.plugins as VP

    class Reg:
        async def playback_requirements(self, provider, ref):
            return {"key_system": "com.widevine.alpha"}
    monkeypatch.setattr(VP, "registry", Reg())
    assert await WP.requirements_of(TARGET) == {"key_system": "com.widevine.alpha"}


@pytest.mark.asyncio
async def test_a_silent_provider_means_legacy(monkeypatch):
    # absence of metadata preserves the legacy behavior: the core never
    # infers DRM from anything else
    import vass.plugins as VP

    class Reg:
        pass                      # no playback_requirements at all
    monkeypatch.setattr(VP, "registry", Reg())
    assert await WP.requirements_of(TARGET) is None
    assert await WP.requirements_of({}) is None


@pytest.mark.asyncio
async def test_a_broken_provider_never_blocks_the_road(monkeypatch):
    import vass.plugins as VP

    class Reg:
        async def playback_requirements(self, provider, ref):
            raise RuntimeError("boom")
    monkeypatch.setattr(VP, "registry", Reg())
    assert await WP.requirements_of(TARGET) is None


# --- the happy path -----------------------------------------------------------

@pytest.mark.asyncio
async def test_order_happy_path(db, show, ha, origin, drm_provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="req-1")
    assert out["ok"] is True
    assert out["browser"] is False
    assert out["via"] == "webplayer"
    assert out["state"] == "opening"
    lid = out["launch_id"]
    uuidlib.UUID(lid)                     # a UUID, and a public one
    assert out["title"] == "La luz"
    assert out["player"] == "Despacho"
    # no media rides to Firefox: no url, no drm, no tracks
    assert "url" not in out and "drm" not in out and "tracks" not in out
    o = db.get(WebLaunch, lid)
    assert o is not None
    assert o.state == "opening" and o.user_id == 1 and o.player_id == show.id
    assert o.expires_at and o.expires_at > utcnow()
    # the order went out through the generic door, args as a JSON string
    assert len(ha) == 1
    domain, service, data = ha[0]
    assert (domain, service) == ("esphome", "despacho_addon_command")
    assert data["addon"] == "techo5-webplayer"
    assert data["command"] == "play"
    assert json.loads(data["args"]) == {
        "url": f"https://va.example.org/player/r/{lid}"}


@pytest.mark.asyncio
async def test_a_successful_order_supersedes_the_native_session(db, show,
                                                                 ha, origin,
                                                                 drm_provider):
    old = PlaybackSession(user_id=1, player_id=show.id, item_ref="plex:x",
                          title="Canal nativo", state="playing")
    db.add(old)
    db.commit()
    await PB.play(db, None, 1, show.id, TARGET, request_id="r-sup")
    db.refresh(old)
    assert old.state == "stopped"         # the order took the destination


# --- concurrency and idempotency ----------------------------------------------

@pytest.mark.asyncio
async def test_the_same_request_id_returns_the_same_order(db, show, ha,
                                                           origin, drm_provider):
    a = await PB.play(db, None, 1, show.id, TARGET, request_id="req-dup")
    b = await PB.play(db, None, 1, show.id, TARGET, request_id="req-dup")
    assert a["launch_id"] == b["launch_id"]
    assert len(ha) == 1                   # the add-on was told once


@pytest.mark.asyncio
async def test_a_second_order_while_busy_is_409(db, show, ha, origin,
                                                drm_provider):
    await PB.play(db, None, 1, show.id, TARGET, request_id="r1")
    with pytest.raises(HTTPException) as e:
        await PB.play(db, None, 1, show.id, TARGET, request_id="r2")
    assert e.value.status_code == 409
    assert "webplayer order" in e.value.detail
    assert len(ha) == 1                   # the busy one was not commanded


# --- failure releases, it never cuts ------------------------------------------

@pytest.mark.asyncio
async def test_ha_failure_releases_the_reservation_and_touches_nothing(db,
                                                                        show, ha,
                                                                        origin,
                                                                        drm_provider,
                                                                        monkeypatch):
    from vass import ha as ha_mod

    async def boom(*a, **k):
        raise ha_mod.HAError("addon offline")
    monkeypatch.setattr(ha_mod, "call_service", boom)
    # a playback that was already running must NOT be cut
    old = PlaybackSession(user_id=1, player_id=show.id, item_ref="plex:x",
                          title="Sonando", state="playing")
    db.add(old)
    db.commit()
    with pytest.raises(HTTPException) as e:
        await PB.play(db, None, 1, show.id, TARGET, request_id="r-fail")
    assert e.value.status_code == 502
    o = db.exec(select(WebLaunch).where(
        WebLaunch.request_id == "r-fail")).first()
    assert o is not None
    assert o.state == "error"             # terminal: the player is free
    assert "addon offline" in o.error     # sanitized reason kept
    db.refresh(old)
    assert old.state == "playing"         # untouched
    # the destination is free again: a new order goes through
    async def ok_call(url, token, domain, service, data=None):
        ha.append((domain, service, dict(data or {})))
    monkeypatch.setattr(ha_mod, "call_service", ok_call)
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-after")
    assert out["state"] == "opening"


@pytest.mark.asyncio
async def test_a_misconfigured_destination_fails_before_reserving(db, ha,
                                                                   origin,
                                                                   drm_provider):
    p = Player(name="Sin puerta", kind="techo5", config_json="{}")
    db.add(p)
    db.commit()
    db.refresh(p)
    try:
        with pytest.raises(HTTPException) as e:
            await PB.play(db, None, 1, p.id, TARGET, request_id="r-door")
        assert e.value.status_code == 400
        assert db.exec(select(WebLaunch).where(
            WebLaunch.player_id == p.id)).first() is None
    finally:
        db.delete(p)
        db.commit()


# --- the routing table (§5) ---------------------------------------------------

@pytest.mark.asyncio
async def test_group_never_fans_out_protected_content(db, ha, origin,
                                                       drm_provider):
    show = Player(name="Despacho", kind="techo5",
                  config_json=json.dumps(SHOW_CFG))
    other = Player(name="Salón", kind="techo5",
                   config_json='{"play_service": "esphome.salon_play_video"}')
    db.add_all([show, other])
    db.commit()
    db.refresh(show)
    db.refresh(other)
    grp = Player(name="Casa", kind="group",
                 config_json=json.dumps({"members": [show.id, other.id]}))
    db.add(grp)
    db.commit()
    db.refresh(grp)
    try:
        with pytest.raises(HTTPException) as e:
            await PB.play(db, None, 1, grp.id, TARGET)
        assert e.value.status_code == 400
        assert "single screen" in e.value.detail
        assert ha == []                   # nothing launched, nothing resolved
        assert db.exec(select(WebLaunch).where(
            WebLaunch.player_id.in_([show.id, other.id]))).first() is None
    finally:
        db.exec(delete(WebLaunch).where(WebLaunch.player_id.in_([show.id, other.id])))
        db.delete(grp)
        db.delete(show)
        db.delete(other)
        db.commit()


@pytest.mark.asyncio
async def test_without_the_opt_in_drm_content_keeps_the_honest_400(db, ha,
                                                                   origin,
                                                                   drm_provider):
    p = Player(name="Sin opt-in", kind="techo5",
               config_json='{"play_service": "esphome.x_play_video"}')
    db.add(p)
    db.commit()
    db.refresh(p)
    try:
        with pytest.raises(HTTPException) as e:
            await PB.play(db, None, 1, p.id, TARGET)
        assert e.value.status_code == 400
        assert "Web" in e.value.detail    # the legacy refusal says who can
        assert db.exec(select(WebLaunch).where(
            WebLaunch.player_id == p.id)).first() is None
        assert ha == []
    finally:
        db.delete(p)
        db.commit()


@pytest.mark.asyncio
async def test_flag_off_keeps_everything_legacy(db, show, ha, drm_provider,
                                                monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", False)
    with pytest.raises(HTTPException) as e:
        await PB.play(db, None, 1, show.id, TARGET)
    assert e.value.status_code == 400     # the DRM wall, as always
    assert ha == []
    assert db.exec(select(WebLaunch).where(
        WebLaunch.player_id == show.id)).first() is None


# --- scoped controls (W4) ------------------------------------------------------

@pytest.mark.asyncio
async def test_stop_closes_the_live_order_scoped(db, show, ha, origin,
                                                  drm_provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-stop")
    lid = out["launch_id"]
    res = await PB.stop(db, show.id)
    assert res["ok"] is True
    stops = [c for c in ha if c[2].get("command") == "stop"]
    assert len(stops) == 1
    assert stops[0][2]["addon"] == "techo5-webplayer"
    assert json.loads(stops[0][2]["args"]) == {"launch_id": lid}
    # the native stop_video never fires for a webplayer destination
    assert not [c for c in ha if c[1] == "despacho_stop_video"]
    assert db.get(WebLaunch, lid).state == "stopped"


@pytest.mark.asyncio
async def test_explicit_launch_id_stops_exactly_that_order(db, show, ha,
                                                            origin, drm_provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-x")
    lid = out["launch_id"]
    res = await PB.stop(db, show.id, launch_id=lid)
    assert res["launch_id"] == lid
    assert db.get(WebLaunch, lid).state == "stopped"
    # unknown id: honest 404
    with pytest.raises(HTTPException) as e:
        await PB.stop(db, show.id, launch_id=str(uuidlib.uuid4()))
    assert e.value.status_code == 404
    # repeating a finished stop fires no control at all
    n = len(ha)
    await PB.stop(db, show.id, launch_id=lid)
    assert len(ha) == n


@pytest.mark.asyncio
async def test_a_late_stop_for_another_destination_is_stale(db, show, ha,
                                                             origin,
                                                             drm_provider):
    other = Player(name="Salón", kind="techo5",
                   config_json=json.dumps({
                       "play_service": "esphome.salon_play_video",
                       "webplayer": True}))
    db.add(other)
    db.commit()
    db.refresh(other)
    try:
        out = await PB.play(db, None, 1, other.id, TARGET, request_id="r-o")
        with pytest.raises(HTTPException) as e:
            await PB.stop(db, show.id, launch_id=out["launch_id"])
        assert e.value.status_code == 409
        assert "stale" in e.value.detail.lower()
        # the other order lives on, untouched
        assert db.get(WebLaunch, out["launch_id"]).state == "opening"
    finally:
        db.exec(delete(WebLaunch).where(WebLaunch.player_id == other.id))
        db.delete(other)
        db.commit()


@pytest.mark.asyncio
async def test_pause_and_resume_are_scoped_to_the_order(db, show, ha, origin,
                                                         drm_provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-p")
    lid = out["launch_id"]
    await PB.pause(db, show.id)
    await PB.resume(db, show.id)
    for cmd in ("pause", "resume"):
        calls = [c for c in ha if c[2].get("command") == cmd]
        assert len(calls) == 1
        assert json.loads(calls[0][2]["args"]) == {"launch_id": lid}
    # the firmware's pause_video/resume_video never fire for a webplayer
    # session: they would target the native player
    assert not [c for c in ha
                if c[1] in ("despacho_pause_video", "despacho_resume_video")]


# --- finish: the centralized close --------------------------------------------

@pytest.mark.asyncio
async def test_finish_is_idempotent(db, show, ha, origin, drm_provider):
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-fin")
    lid = out["launch_id"]
    a = await WP.finish(db, lid)
    n = len(ha)
    b = await WP.finish(db, lid)          # second: honest no-op
    assert a["state"] == "stopped" and b["state"] == "stopped"
    assert len(ha) == n                   # no control fired twice
    with pytest.raises(HTTPException) as e:
        await WP.finish(db, str(uuidlib.uuid4()))
    assert e.value.status_code == 404


@pytest.mark.asyncio
async def test_a_late_finish_never_touches_the_new_order(db, show, ha,
                                                          origin, drm_provider):
    # W5 ensayo 3: A → stop → B → late A must leave B alive
    a = await PB.play(db, None, 1, show.id, TARGET, request_id="r-a")
    await WP.finish(db, a["launch_id"])
    b = await PB.play(db, None, 1, show.id, TARGET, request_id="r-b")
    n = len(ha)
    await WP.finish(db, a["launch_id"])   # the late one
    assert db.get(WebLaunch, b["launch_id"]).state == "opening"
    assert len(ha) == n                   # no control fired for A


@pytest.mark.asyncio
async def test_finish_closes_va_side_when_the_screen_fails(db, show, ha,
                                                            origin,
                                                            drm_provider,
                                                            monkeypatch):
    from vass import ha as ha_mod

    async def stop_fails(url, token, domain, service, data=None):
        if (data or {}).get("command") != "play":
            raise ha_mod.HAError("renderer down")
        ha.append((domain, service, dict(data or {})))
    monkeypatch.setattr(ha_mod, "call_service", stop_fails)
    out = await PB.play(db, None, 1, show.id, TARGET, request_id="r-dead")
    lid = out["launch_id"]
    res = await WP.finish(db, lid)        # the screen fails: VA still closes
    assert res["state"] == "stopped"
    assert db.get(WebLaunch, lid).state == "stopped"


# --- expiry --------------------------------------------------------------------

def test_sweep_expires_stale_orders_without_replaying(db, show):
    stale = WebLaunch(launch_id=str(uuidlib.uuid4()), user_id=1,
                      player_id=show.id, state="opening",
                      expires_at=utcnow() - timedelta(seconds=1))
    fresh = WebLaunch(launch_id=str(uuidlib.uuid4()), user_id=1,
                      player_id=show.id, state="opening",
                      expires_at=utcnow() + timedelta(seconds=30))
    db.add_all([stale, fresh])
    db.commit()
    assert WP.sweep(db, show.id) == 1
    db.refresh(stale)
    db.refresh(fresh)
    assert stale.state == "error" and stale.error == "expired"
    assert fresh.state == "opening"      # the deadline only bites when passed
    # and the expired one frees the destination for a new order
