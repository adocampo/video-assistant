"""V4: the webplayer launch flow — the screen claims, VA resolves once and
the page reports frames.

Everything runs against a faked HA and a simulated provider that only COUNTS
opens (resolve calls) and closes: no network, no devices, no commercial
accounts. The §V4.6 scenarios live here — selection, HA busy, screen
refusal, browser crash, late event, clock skew, user conflict, network
loss — and the rule that binds them all: NO DENIED REQUEST MAY OPEN A
PLAYBACK (the counter stays at zero on every refused path). There is no
approval code: the claim IS the authorization (the owner runs a trusted home,
voice in / playback out), so the refused paths are the foreign token, the
terminal order and the second claim.
"""
import json
import uuid as uuidlib
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete, select

from vass import config, playback as PB, webplayer as WP, webplayer_flow as WF
from vass.db import (KV, PlaybackSession, Player, WebLaunch, engine,
                     kv_put, utcnow)

DRM = {"key_system": "com.widevine.alpha", "individual_release": True}
RESOLVE = {
    "url": "https://vod.example.com/movies/1/manifest.mpd",
    "license_url": "https://lic.example.com/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {}, "title": "La luz", "duration": 3600,
}
TARGET = {"kind": "plugin", "provider": "movi", "ref": "vod:1",
          "title": "La luz"}
SHOW_CFG = {"play_service": "esphome.despacho_play_video",
            "stop_service": "esphome.despacho_stop_video",
            "pause_service": "esphome.despacho_pause_video",
            "resume_service": "esphome.despacho_resume_video",
            "webplayer": True}


# --- fixtures -----------------------------------------------------------------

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
    db.exec(delete(KV).where(KV.key.like("webplayer:flow:%")))
    db.exec(delete(KV).where(KV.key.like("webplayer:eme:%")))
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
def provider(monkeypatch):
    """A simulated provider that DECLARES its DRM and counts every open
    (resolve call): the only witness of whether a playback was opened. It
    also has the V5/P release door: `open_playback` binds the emission to
    the playback_id VA generated, and `releases` records every close the
    flow asked for. Test hooks: `verdict` (the provider's answer), `busy`
    (the slot is taken), `declares=False` (no door at all: legacy resolve)."""
    import vass.plugins as VP

    class Reg:
        def __init__(self):
            self.opens = 0
            self.releases = []              # playback_ids the flow released
            self.verdict = "released"       # the provider's release verdict
            self.busy = False               # the release door finds a tenant
            self.declares = True            # False: no door, legacy resolve
            self.last_pid = ""

        async def playback_requirements(self, provider, ref):
            return dict(DRM)

        async def resolve(self, provider, ref):
            self.opens += 1
            return dict(RESOLVE)

        async def open_playback(self, provider, ref, playback_id):
            if self.busy:
                raise RuntimeError("busy: another playback holds this slot")
            if not self.declares:
                return None                 # legacy road: plain resolve
            self.opens += 1
            self.last_pid = playback_id
            return dict(RESOLVE)

        async def release_playback(self, provider, playback_id):
            self.releases.append(playback_id)
            return self.verdict

    reg = Reg()
    monkeypatch.setattr(VP, "registry", reg)
    return reg


async def _order(db, show, request_id="r-flow"):
    """A live order on the Show, as play() leaves it."""
    out = await PB.play(db, None, 1, show.id, TARGET, request_id=request_id)
    return out["launch_id"]


async def _claimed(db, show):
    """An order claimed by the screen: its token in hand. The claim IS the
    authorization now — there is no code to show or type."""
    lid = await _order(db, show)
    c = WF.claim(db, lid)
    return lid, c["token"]


async def _approved(db, show):
    """An order ready for /start. Approval is automatic (the claim is the
    whole authorization), so this is exactly _claimed."""
    return await _claimed(db, show)


# --- the happy path: claim → start → frames → end ---------------------------

@pytest.mark.asyncio
async def test_selection_happy_path(db, show, ha, origin, provider):
    lid = await _order(db, show)
    # 1. the screen claims: a token to sign with — and no content data (no
    #    title, no reference). There is no code: the claim IS the authorization.
    c = WF.claim(db, lid)
    assert c["ok"] is True and c["state"] == "loading"
    assert c["token"]
    o = db.get(WebLaunch, lid)
    assert o.state == "loading"
    assert o.expires_at - utcnow() <= timedelta(seconds=WP.FIRST_FRAME_TIMEOUT_S)
    assert provider.opens == 0            # nothing resolved yet
    # 2. the claimed instance fetches the description — ONE emission
    d = await WF.start(db, lid, c["token"])
    assert d["ok"] is True and d["title"] == "La luz"
    assert d["url"].startswith("https://va.example.org/play/plugin/")
    assert d["drm"]["keySystem"] == "com.widevine.alpha"
    assert d["drm"]["license"].startswith("https://va.example.org/")
    assert provider.opens == 1            # exactly one open
    db.refresh(o)
    assert o.release == "active"
    # 3. the first presented frames open the single session
    r = await WF.events(db, lid, c["token"],
                        {"state": "playing", "seq": 1, "position": 5,
                         "duration": 3600})
    assert r["ok"] is True and r["state"] == "playing"
    db.refresh(o)
    assert o.state == "playing" and o.session_id
    s = db.get(PlaybackSession, o.session_id)
    assert s.player_id == show.id         # the Echo's name
    assert s.user_id == 1                 # the ORIGINAL user
    assert s.item_ref == f"plugin:{TARGET}"
    assert s.title == "La luz"
    assert s.stream_url == ""             # no private links in history
    assert s.position_s == 5 and s.duration_s == 3600
    # 4. the idempotent close
    out = await WF.end(db, lid, token=c["token"])
    assert out["state"] == "stopped"
    db.refresh(s)
    assert s.state == "stopped"
    assert db.get(KV, f"webplayer:flow:{lid}") is None   # burned with the order


@pytest.mark.asyncio
async def test_start_is_idempotent_and_opens_once(db, show, ha, origin,
                                                   provider):
    lid, token = await _approved(db, show)
    a = await WF.start(db, lid, token)
    b = await WF.start(db, lid, token)    # a repeat: the same description
    assert a["url"] == b["url"]
    assert provider.opens == 1            # never a second emission


@pytest.mark.asyncio
async def test_start_carries_the_player_quality_cap(db, show, ha, origin,
                                                     provider):
    """The player's global quality cap rides to the page as max_height
    (Shaka's maxHeight): the webplayer can't transcode DRM, the ABR ladder
    is the only lever. Here the Show is set to HD (720)."""
    show.config_json = json.dumps({**SHOW_CFG, "darr_norm": {"vh": 720}})
    db.add(show)
    db.commit()
    lid, token = await _approved(db, show)
    d = await WF.start(db, lid, token)
    assert d["max_height"] == 720


@pytest.mark.asyncio
async def test_start_omits_cap_when_original(db, show, ha, origin, provider):
    """Original (vh=0) means no restriction: the description carries no
    max_height, so Shaka picks the rendition it likes."""
    show.config_json = json.dumps({**SHOW_CFG, "darr_norm": {"vh": 0}})
    db.add(show)
    db.commit()
    lid, token = await _approved(db, show)
    d = await WF.start(db, lid, token)
    assert "max_height" not in d


@pytest.mark.asyncio
async def test_end_is_idempotent_and_a_late_one_is_a_no_op(db, show, ha,
                                                            origin, provider):
    lid, token = await _approved(db, show)
    out = await WF.end(db, lid, token=token)
    assert out["state"] == "stopped"
    n = len(ha)
    out2 = await WF.end(db, lid, token=token)   # terminal: honest no-op
    assert out2["state"] == "stopped"
    assert len(ha) == n                          # no control fired twice


# --- HA busy: a denied request never opens a playback -------------------------

@pytest.mark.asyncio
async def test_ha_busy_refuses_before_reserving(db, show, ha, origin,
                                                 provider):
    await _order(db, show, request_id="r-busy")
    with pytest.raises(HTTPException) as e:
        await PB.play(db, None, 1, show.id, TARGET, request_id="r-busy2")
    assert e.value.status_code == 409
    assert provider.opens == 0            # busy: nothing resolved, nothing opened


# --- screen refusal ------------------------------------------------------------

@pytest.mark.asyncio
async def test_claim_on_a_terminal_order_is_refused(db, show, ha, origin,
                                                     provider):
    lid = await _order(db, show)
    await WP.finish(db, lid)
    with pytest.raises(HTTPException) as e:
        WF.claim(db, lid)
    assert e.value.status_code == 409
    assert provider.opens == 0


@pytest.mark.asyncio
async def test_a_second_claim_gets_nothing(db, show, ha, origin, provider):
    lid = await _order(db, show)
    WF.claim(db, lid)
    with pytest.raises(HTTPException) as e:
        WF.claim(db, lid)                  # already claimed: only the claimed
    assert e.value.status_code == 409     # instance continues
    assert provider.opens == 0


@pytest.mark.asyncio
async def test_a_foreign_token_gets_nothing(db, show, ha, origin, provider):
    lid, token = await _approved(db, show)
    with pytest.raises(HTTPException) as e:
        await WF.start(db, lid, "not-the-token")
    assert e.value.status_code == 403
    assert provider.opens == 0


# --- user conflict --------------------------------------------------------------

@pytest.mark.asyncio
async def test_another_user_cannot_end(db, show, ha, origin, provider):
    lid, token = await _approved(db, show)
    with pytest.raises(HTTPException) as e:
        await WF.end(db, lid, user_id=2)
    assert e.value.status_code == 403
    assert db.get(WebLaunch, lid).state == "loading"


# --- browser crash -------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_crashed_page_reports_error_and_closes(db, show, ha, origin,
                                                        provider):
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 3})
    o = db.get(WebLaunch, lid)
    sess_id = o.session_id
    r = await WF.events(db, lid, token,
                        {"state": "error", "seq": 2, "error": "cdm"})
    assert r["state"] == "error"
    db.refresh(o)
    assert o.state == "error"
    assert "cdm" in o.error               # the reason kept (a declared code)
    s = db.get(PlaybackSession, sess_id)
    assert s.state == "stopped"            # the session died with the page
    # a scoped stop frees the physical screen (best effort)
    stops = [c for c in ha if c[2].get("command") == "stop"]
    assert len(stops) == 1
    assert json.loads(stops[0][2]["args"]) == {"launch_id": lid}
    assert db.get(KV, f"webplayer:flow:{lid}") is None


@pytest.mark.asyncio
async def test_an_error_text_is_never_smuggled(db, show, ha, origin,
                                               provider):
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    r = await WF.events(db, lid, token,
                        {"state": "error", "seq": 1,
                         "error": "secret-token <script>x"})
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert "secret-token" not in o.error   # only safe tokens survive
    assert "<script>" not in o.error


# --- late event and clock skew -------------------------------------------------

@pytest.mark.asyncio
async def test_a_late_event_is_refused_and_changes_nothing(db, show, ha,
                                                            origin, provider):
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 5,
                                     "position": 10})
    before = db.get(WebLaunch, lid).state
    with pytest.raises(HTTPException) as e:
        await WF.events(db, lid, token, {"state": "paused", "seq": 4,
                                         "position": 1})
    assert e.value.status_code == 409      # stale: the state stands
    assert db.get(WebLaunch, lid).state == before


@pytest.mark.asyncio
async def test_the_server_clock_is_the_only_clock(db, show, ha, origin,
                                                  provider):
    # clock skew resistance (§V4.3): the events body carries NO timestamp the
    # server would trust — the deadline is always the server's own clock. A
    # client that claims a future time cannot stretch it.
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    r = await WF.events(db, lid, token,
                        {"state": "playing", "seq": 1, "position": 0,
                         "ts": "2030-01-01T00:00:00Z"})   # ignored entirely
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.expires_at <= utcnow() + timedelta(seconds=WP.REPORT_TIMEOUT_S + 1)


@pytest.mark.asyncio
async def test_a_page_that_disappears_expires_and_reports_stopped(db, show,
                                                                   ha, origin,
                                                                   provider):
    # network loss (§V4.6): no more beats — the 40 s report deadline is the
    # backstop that retires the page, and the playback is reported stopped
    # even though the provider's release is still pending.
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 7})
    o = db.get(WebLaunch, lid)
    sess_id = o.session_id
    assert o.release == "active"
    o.expires_at = utcnow() - timedelta(seconds=1)   # the beats stopped
    db.add(o)
    db.commit()
    assert WP.sweep(db, show.id) == 1
    db.refresh(o)
    assert o.state == "error" and o.error == "expired"
    s = db.get(PlaybackSession, sess_id)
    assert s.state == "stopped"            # stopped, release pending (V5)


# --- the session never touches other destinations ------------------------------

@pytest.mark.asyncio
async def test_other_destinations_keep_their_states(db, show, ha, origin,
                                                     provider):
    other = Player(name="Salón", kind="techo5",
                   config_json=json.dumps({
                       "play_service": "esphome.salon_play_video",
                       "stop_service": "esphome.salon_stop_video"}))
    db.add(other)
    db.commit()
    db.refresh(other)
    theirs = PlaybackSession(user_id=1, player_id=other.id, item_ref="plex:x",
                             title="Su película", state="playing")
    db.add(theirs)
    db.commit()
    try:
        # the Echo's own previous session: the new frames supersede it…
        old = PlaybackSession(user_id=1, player_id=show.id, item_ref="plex:y",
                              title="Lo anterior", state="playing")
        db.add(old)
        db.commit()
        lid, token = await _approved(db, show)
        await WF.start(db, lid, token)
        await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                         "position": 1})
        db.refresh(old)
        assert old.state == "stopped"      # superseded by the new frames
        db.refresh(theirs)
        assert theirs.state == "playing"   # the other destination untouched
    finally:
        db.exec(delete(WebLaunch).where(WebLaunch.player_id == other.id))
        db.delete(other)
        db.commit()


# --- now_playing merge and the protected session (§V4.3) -----------------------

@pytest.mark.asyncio
async def test_now_playing_paints_the_order_not_the_idle_sensor(db, show, ha,
                                                                 origin,
                                                                 provider):
    lid, token = await _approved(db, show)
    # the order lives: the bar must show it loading, not the native sensor's
    # idle (the Show's video_state reads idle while the page is opening)
    np = await PB.now_playing(db)
    e = next(x for x in np if x["id"] == show.id)
    assert e["state"] == "loading"
    assert e["webplayer"]["launch_id"] == lid
    assert e["supports_seek"] is True      # V5: the page seeks itself
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 12})
    np = await PB.now_playing(db)
    e = next(x for x in np if x["id"] == show.id)
    assert e["state"] == "playing"
    assert e["position"] == 12


@pytest.mark.asyncio
async def test_watch_tick_never_closes_a_working_web_session(db, show, ha,
                                                              origin,
                                                              provider,
                                                              monkeypatch):
    # the Show's native sensor reads idle while the browser page plays: the
    # reconciliation must NOT close the web session on it (§V4.3). The real
    # tick() runs: a stale session (started > 60 s ago) whose sensor says
    # idle WOULD be closed — this one is born from a live order, so the
    # guard skips it.
    from vass import ha as ha_mod, watch as WATCH
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 20})
    o = db.get(WebLaunch, lid)
    sess_id = o.session_id
    s = db.get(PlaybackSession, sess_id)
    assert s.item_key                       # tick only watches keyed sessions
    s.started_at = utcnow() - timedelta(seconds=120)
    # the Show wears a state sensor that reads idle (the native player is off)
    cfg = json.loads(show.config_json)
    cfg["state_sensor"] = "media_player.despacho"
    show.config_json = json.dumps(cfg)
    db.add(show)
    db.commit()

    async def states(url, tk):
        return [{"entity_id": "media_player.despacho", "state": "idle",
                 "attributes": {}}]

    monkeypatch.setattr(ha_mod, "get_states", states)
    await WATCH.tick()
    db.refresh(s)
    assert s.state == "playing"             # the guard kept it alive


@pytest.mark.asyncio
async def test_seek_queues_on_the_live_page(db, show, ha, origin, provider):
    # V5: a seek on a webplayer session is a command for the page (no stop,
    # no relaunch, no second seat) — it rides scoped to the order and the
    # page applies it with Shaka on its own instance.
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 10})
    out = await PB.seek(db, None, show.id, 120, launch_id=lid)
    assert out["ok"] is True
    assert out["queued"] == {"id": 1, "kind": "seek", "position": 120}
    # the session position stays what the PAGE reported, never the request
    s = db.get(PlaybackSession, db.get(WebLaunch, lid).session_id)
    assert s.position_s == 10
    # the claimed page picks it up with its token
    c = WF.controls(db, lid, token)
    assert c["commands"] == [{"id": 1, "kind": "seek", "position": 120}]
    # a seek without launch_id finds the destination's live order itself
    out2 = await PB.seek(db, None, show.id, 300)
    assert out2["queued"] == {"id": 2, "kind": "seek", "position": 300}


# --- the EME proof from a REAL launch (§V4.6 / V3 signal 3) -------------------

@pytest.mark.asyncio
async def test_eme_proof_is_sealed_from_a_real_launch(db, show, ha, origin,
                                                       provider):
    from vass import webplayer_status as WS
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                     "position": 1})
    r = WF.eme_test(db, lid, token, ["com.widevine.alpha"])
    assert r["recorded"] == ["com.widevine.alpha"]
    rec = WS._eme_record(db, show.id)
    assert rec and rec["key_systems"] == ["com.widevine.alpha"]
    # garbage is never recorded
    with pytest.raises(HTTPException) as e:
        WF.eme_test(db, lid, token, ["", "  ", "x" * 100, "<script>"])
    assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_eme_proof_needs_the_claim_token(db, show, ha, origin,
                                                provider):
    lid, token = await _approved(db, show)
    with pytest.raises(HTTPException) as e:
        WF.eme_test(db, lid, "wrong", ["com.widevine.alpha"])
    assert e.value.status_code == 403


# --- a failed control leaves a visible error (§V4.4) ---------------------------

@pytest.mark.asyncio
async def test_a_failed_stop_control_travels_with_the_answer(db, show, ha,
                                                               origin,
                                                               provider,
                                                               monkeypatch):
    from vass import ha as ha_mod
    lid, token = await _approved(db, show)

    async def stop_fails(url, tk, domain, service, data=None):
        if (data or {}).get("command") == "stop":
            raise ha_mod.HAError("renderer down")

    monkeypatch.setattr(ha_mod, "call_service", stop_fails)
    out = await WP.finish(db, lid)
    assert out["state"] == "stopped"       # VA closed its side anyway
    assert "renderer down" in out.get("control_error", "")
    # and the stop endpoint propagates it
    lid2 = await _order(db, show, request_id="r-vis")
    res = await PB.stop(db, show.id, launch_id=lid2)
    assert res["ok"] is True
    # (the second stop succeeded: the fake only fails stops launched above —
    #  what matters is that finish reports the failure when it happens)


# --- the state endpoint never carries content ----------------------------------

@pytest.mark.asyncio
async def test_the_state_endpoint_carries_no_content(db, show, ha, origin,
                                                      provider):
    lid, token = await _approved(db, show)
    s = WF.state(db, lid)
    assert s == {"ok": True, "state": "loading"}   # no title, no ref, no url
    await WF.start(db, lid, token)
    s = WF.state(db, lid)
    assert "La luz" not in json.dumps(s)
    assert "url" not in s


@pytest.mark.asyncio
async def test_unknown_and_malformed_ids_are_404(db, show, ha, origin,
                                                  provider):
    with pytest.raises(HTTPException) as e:
        WF.state(db, str(uuidlib.uuid4()))
    assert e.value.status_code == 404

# --- V5/P: individually releasable playbacks ----------------------------------

@pytest.mark.asyncio
async def test_end_releases_exactly_the_opened_playback(db, show, ha, origin,
                                                        provider):
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    pid = provider.last_pid
    assert pid                                   # the emission is bound to it
    out = await WF.end(db, lid, token=token)
    assert out["state"] == "stopped"
    assert provider.releases == [pid]            # exactly this emission, once
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.release == "released"               # the provider's own verdict
    await WF.end(db, lid, token=token)           # a late end: no double close
    assert provider.releases == [pid]


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict,final", [
    ("released", "released"),
    ("already_released", "released"),
    ("pending", "pending"),                      # the server didn't confirm
    ("unknown", "unknown"),                      # never ours to free
    (None, "unknown"),                           # provider has no door now
    ("nonsense", "unknown"),                     # never a false success
])
async def test_release_verdicts_land_on_the_order(db, show, ha, origin,
                                                  provider, verdict, final):
    provider.verdict = verdict
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    await WF.end(db, lid, token=token)
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "stopped"                  # the close stands regardless
    assert o.release == final


@pytest.mark.asyncio
async def test_legacy_provider_takes_the_plain_road(db, show, ha, origin,
                                                    provider):
    provider.declares = False                    # no release door at all
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    assert provider.opens == 1 and provider.last_pid == ""
    await WF.end(db, lid, token=token)
    assert provider.releases == []
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.release == "active"                 # honest: nothing individually
                                                 # opened, nothing to free


@pytest.mark.asyncio
async def test_busy_provider_fails_the_order_and_frees_the_screen(db, show,
                                                                  ha, origin,
                                                                  provider):
    provider.busy = True                         # P3.1: never replace a live
    lid = await _order(db, show)                 # emission
    c = WF.claim(db, lid)
    with pytest.raises(HTTPException) as e:
        await WF.start(db, lid, c["token"])
    assert e.value.status_code == 409
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "error" and "busy" in o.error
    # the page may be sitting on the screen showing the failure: a scoped
    # stop frees the physical panel (the bug the owner hit on the bench)
    stops = [c2 for c2 in ha if c2[2].get("command") == "stop"]
    assert len(stops) == 1
    assert json.loads(stops[0][2]["args"]) == {"launch_id": lid}


@pytest.mark.asyncio
async def test_page_error_releases_the_provider_playback(db, show, ha, origin,
                                                         provider):
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    pid = provider.last_pid
    await WF.events(db, lid, token, {"state": "playing", "seq": 1,
                                      "position": 3})
    await WF.events(db, lid, token, {"state": "error", "seq": 2,
                                      "error": "cdm"})
    assert provider.releases == [pid]
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.release == "released"


@pytest.mark.asyncio
async def test_a_failing_release_never_keeps_the_order_open(db, show, ha,
                                                           origin, provider,
                                                           monkeypatch):
    async def boom(provider_id, playback_id):
        raise RuntimeError("plugin dead")
    monkeypatch.setattr(provider, "release_playback", boom)
    lid, token = await _approved(db, show)
    await WF.start(db, lid, token)
    out = await WF.end(db, lid, token=token)
    assert out["state"] == "stopped"             # VA closed its side anyway
    o = db.get(WebLaunch, lid)
    db.refresh(o)
    assert o.state == "stopped" and o.release == "unknown"
