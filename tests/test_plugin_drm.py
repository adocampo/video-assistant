"""Fase 3 — DRM de plugins (Widevine): contrato, honestidad y relay.

El contrato (docs/plugins.md): un resolve que anuncia `license_url` +
`keySystem` es DASH con DRM — el core relayea TODO (manifest, segmentos y
licencia, con las headers del resolve) y solo el reproductor Web puede con
él: mandarlo a otro aparato es un 400 claro. Todo con orígenes falsos, sin
red: el licensor mock devuelve 40 bytes como manda el guion."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from vass import playback as PB
from vass.db import Player
from vass.routers import playback as RP

# un DASH VOD a la manera de Movistar: SegmentTemplate relativo, PSSH
# Widevine embebido y un host de segmentos que el propio manifest nombra
MPD = """<?xml version="1.0" encoding="UTF-8"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" mediaPresentationDuration="PT60S">
<Period><AdaptationSet mimeType="video/mp4">
<ContentProtection schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"><cenc:pssh>AAAAcHNzaA==</cenc:pssh></ContentProtection>
<SegmentTemplate initialization="$RepresentationID$-init.m4s" media="$RepresentationID$-$Number$.m4s"/>
<BaseURL>https://cdn.other.example/v/</BaseURL>
<Representation id="v1" bandwidth="1000"/>
</AdaptationSet></Period></MPD>"""

RESOLVE = {
    "url": "https://vod.example.com/movies/3426541/manifest.mpd",
    "license_url": "https://lic.example.com/TFAESP/wvls/contentlicenseservice/v1/licenses",
    "keySystem": "com.widevine.alpha",
    "headers": {"x-tcdn-token": "jwt-cdn", "nv-authorizations": "c-token"},
    "title": "La luz", "duration": 6928,
}


def _fake_reg(monkeypatch, result):
    import vass.plugins as VP

    class R:
        async def resolve(self, provider, ref):
            return dict(result)
    monkeypatch.setattr(VP, "registry", R())


def _client():
    app = FastAPI()
    app.include_router(RP.router)
    return TestClient(app)


# --- el contrato --------------------------------------------------------------

def test_drm_of_needs_both_and_a_real_url():
    d = PB.drm_of(RESOLVE)
    assert d == {"keySystem": "com.widevine.alpha",
                 "license_url": RESOLVE["license_url"]}
    assert PB.drm_of({"url": "http://o/m.mpd"}) is None
    assert PB.drm_of({"license_url": "https://l", "keySystem": ""}) is None
    assert PB.drm_of({"license_url": "/relativa",
                      "keySystem": "com.widevine.alpha"}) is None


@pytest.mark.asyncio
async def test_resolve_plugin_drm_announces_shaka(monkeypatch):
    # the play response carries everything the web player needs to mount
    # Shaka — and the license it names is OUR relay, never the licensor
    _fake_reg(monkeypatch, RESOLVE)
    br = Player(name="b", kind="browser", config_json="{}")
    r = await PB._resolve_plugin(None, {"provider": "movi", "ref": "vod:1"}, br)
    assert r["url"].endswith("?fmt=mpd")
    tok = PB.relay_token_of(r["url"])
    assert tok
    assert r["drm"]["keySystem"] == "com.widevine.alpha"
    assert r["drm"]["license"].endswith(f"/play/plugin/{tok}/license")
    assert "lic.example.com" not in r["drm"]["license"]
    # the session carries the licensor and its headers: the browser never sees them
    ent = PB.plugin_relay(tok)
    assert ent["license_url"] == RESOLVE["license_url"]
    assert ent["key_system"] == "com.widevine.alpha"
    assert ent["headers"]["nv-authorizations"] == "c-token"
    assert r["title"] == "La luz" and r["duration"] == 6928


@pytest.mark.asyncio
async def test_resolve_plugin_drm_refuses_players_without_widevine(monkeypatch):
    # honesty over a dead stream: the Show/Plex/Dispatcharr can't negotiate a
    # license — the 400 says who can
    _fake_reg(monkeypatch, RESOLVE)
    dev = Player(name="show", kind="techo5",
                 config_json='{"play_service": "esphome.x_play_video"}')
    with pytest.raises(HTTPException) as e:
        await PB._resolve_plugin(None, {"provider": "movi", "ref": "vod:1"}, dev)
    assert e.value.status_code == 400
    assert "Widevine" in e.value.detail and "Web" in e.value.detail


@pytest.mark.asyncio
async def test_resolve_plugin_without_drm_notices_nothing(monkeypatch):
    # the whole DRM road sits behind the license_url check: a plain HLS
    # resolve to a dumb device rides on exactly as before
    async def no_probe(url, headers):
        return {"tracks": None, "dvr": 0, "vod": False}
    monkeypatch.setattr(PB, "probe_master", no_probe)
    _fake_reg(monkeypatch, {"url": "http://o/live.m3u8"})
    dev = Player(name="show", kind="techo5",
                 config_json='{"play_service": "esphome.x_play_video"}')
    r = await PB._resolve_plugin(None, {"provider": "p", "ref": "r"}, dev)
    assert r["url"].endswith("/mp4") and "drm" not in r


@pytest.mark.asyncio
async def test_announced_card_declares_drm(monkeypatch):
    # the ficha declares it too: same keySystem the play response carries
    _fake_reg(monkeypatch, RESOLVE)
    PB._card_cache.clear()
    card = await PB.announced_card("movi", "vod:1")
    assert card["drm"] == "com.widevine.alpha"


@pytest.mark.asyncio
async def test_play_forwards_drm_to_the_browser(monkeypatch):
    # the play response is the SPA's only DRM announcement: if it leaks, the
    # bar never mounts Shaka (regression: play() filtered the key on its way out)
    from sqlmodel import Session, delete
    from vass.db import PlaybackSession, Player, engine
    _fake_reg(monkeypatch, RESOLVE)
    with Session(engine) as db:
        br = Player(name="drm-web", kind="browser", config_json="{}")
        db.add(br)
        db.commit()
        db.refresh(br)
        try:
            out = await pb_play(db, {"kind": "plugin", "provider": "movi",
                                      "ref": "vod:1"}, br.id)
            assert out["browser"] and out["drm"]["keySystem"] == "com.widevine.alpha"
            assert out["drm"]["license"].endswith("/license")
        finally:
            db.exec(delete(PlaybackSession).where(
                PlaybackSession.player_id == br.id))
            db.delete(br)
            db.commit()


async def pb_play(db, target, player_id):
    return await PB.play(db, None, 1, player_id, target)


# --- el relay de licencia -------------------------------------------------------

class _FakeLicensor:
    """httpx.AsyncClient that records the POST and answers 40 bytes."""

    posts: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, content=None, headers=None):
        type(self).posts.append((url, content, dict(headers or {})))
        return SimpleNamespace(content=b"L" * 40, status_code=200,
                               headers={"content-type": "application/octet-stream"})


def _drm_token():
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://vod.example.com/m/manifest.mpd",
                           {"x-tcdn-token": "jwt", "nv-authorizations": "ctok"})
    PB.plugin_relay(tok)["license_url"] = "https://lic.example.com/v1/licenses"
    return tok


def test_license_relay_forwards_body_and_headers(monkeypatch):
    monkeypatch.setattr(_FakeLicensor, "posts", [])
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeLicensor)
    tok = _drm_token()
    c = _client()
    r = c.post(f"/play/plugin/{tok}/license", content=b"PSSHREQ",
               headers={"content-type": "application/octet-stream"})
    assert r.status_code == 200 and len(r.content) == 40
    assert r.headers["content-type"] == "application/octet-stream"
    url, body, hdrs = _FakeLicensor.posts[-1]
    assert url == "https://lic.example.com/v1/licenses"
    assert body == b"PSSHREQ"                       # the binary request, as-is
    assert hdrs["nv-authorizations"] == "ctok"      # the resolve's headers
    assert hdrs["x-tcdn-token"] == "jwt"
    assert hdrs["Content-Type"] == "application/octet-stream"


def test_license_relay_passes_the_licensor_refusal_through(monkeypatch):
    # a 400 {"errorCode":4027} (session not open for this content) must reach
    # Shaka as the origin's honest answer, not dressed up as ours
    class _Refuser(_FakeLicensor):
        async def post(self, url, content=None, headers=None):
            return SimpleNamespace(content=b'{"errorCode":4027}', status_code=400,
                                   headers={"content-type": "application/json"})
    monkeypatch.setattr(RP.httpx, "AsyncClient", _Refuser)
    tok = _drm_token()
    r = _client().post(f"/play/plugin/{tok}/license", content=b"x")
    assert r.status_code == 400 and "4027" in r.text


def test_license_relay_honest_404s():
    c = _client()
    assert c.post("/play/plugin/noexiste/license", content=b"x").status_code == 404
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://o/m.mpd", {})   # a stream without licensor
    assert c.post(f"/play/plugin/{tok}/license", content=b"x").status_code == 404


# --- el relay del manifest DASH ---------------------------------------------------

class _FakeMpdOrigin:
    """httpx.AsyncClient that always answers the fixture MPD."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        return SimpleNamespace(status_code=200, text=MPD, url=url)


def test_mpd_relay_injects_base_and_registers_hosts(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeMpdOrigin)
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://vod.example.com/m/manifest.mpd", {})
    c = _client()
    r = c.get(f"/play/plugin/{tok}?fmt=mpd")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/dash+xml")
    body = r.text
    # ours is the FIRST BaseURL at the MPD level: every relative reference
    # (the $RepresentationID$ templates) resolves against the origin manifest
    assert body.index("<MPD") < body.index("<BaseURL>") < body.index("<Period")
    inj = body[body.index("<BaseURL>"):body.index("</BaseURL>")]
    assert "https://vod.example.com/m/manifest.mpd" in inj
    # the host the manifest itself named joins the session's allow-list —
    # its segments ride the seg relay (the guard lets named hosts through)
    assert "cdn.other.example" in PB.plugin_relay(tok)["hosts"]
    u = PB._plugin_b64u("https://cdn.other.example/v/v1-1.m4s")
    assert c.head(f"/play/plugin/{tok}/seg.m4s?u={u}").status_code == 200
    assert c.head(f"/play/plugin/{tok}/seg.m4s?u={u}").headers["content-type"] \
        == "video/mp4"
    # and a host no manifest ever named stays a 403
    evil = PB._plugin_b64u("https://evil.example/x.m4s")
    assert c.head(f"/play/plugin/{tok}/seg.m4s?u={evil}").status_code == 403


def test_mpd_refresh_via_seg_relay(monkeypatch):
    # a live DASH refresh (the manifest's own <Location>) rides the seg relay
    # and needs the same BaseURL injection, or its relatives resolve against us
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeMpdOrigin)
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://vod.example.com/live/manifest.mpd", {})
    u = PB._plugin_b64u("https://vod.example.com/live/manifest.mpd?tok=rot")
    r = _client().get(f"/play/plugin/{tok}/seg.mpd?u={u}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/dash+xml")
    assert "<BaseURL>" in r.text


def test_mpd_injection_is_surgical():
    # pure text work: the injection lands after the opening tag and escapes
    # the one XML character a URL can carry; a self-closed MPD rides untouched
    out = RP._mpd_inject_base('<MPD a="1&b"><Period/></MPD>', "http://o/m?a=1&b=2")
    assert out == '<MPD a="1&b"><BaseURL>http://o/m?a=1&amp;b=2</BaseURL><Period/></MPD>'
    assert RP._mpd_inject_base("<MPD/>", "http://o/m") == "<MPD/>"


def test_mpd_label_tracks_dresses_hbo_shapes():
    # the HBO Max shape (28-dic): audio sets with no Label (they take the
    # announced names, in order, per language), text sets wearing raw codes
    # (traded for the announced name, Forced/CC hint kept), a set with a real
    # name and a language nobody announced ride untouched
    mpd = (
        "<MPD><Period>"
        '<AdaptationSet contentType="audio" lang="en-US"><ContentProtection a="1">'
        "</ContentProtection><Representation/></AdaptationSet>"
        '<AdaptationSet contentType="audio" lang="en-US"><Representation/></AdaptationSet>'
        '<AdaptationSet contentType="audio" lang="de"><Representation/></AdaptationSet>'
        '<AdaptationSet contentType="text" lang="es-ES"><Label>es-ES Forced</Label></AdaptationSet>'
        '<AdaptationSet contentType="text" lang="bg"><Label>bg</Label></AdaptationSet>'
        '<AdaptationSet contentType="text" lang="ca-ES"><Label>Subtítol propi</Label></AdaptationSet>'
        "</Period></MPD>"
    )
    announced = {"audio": [{"name": "Inglés - Original", "lang": "en-US"},
                           {"name": "Inglés - Descripción de audio", "lang": "en-US"},
                           {"name": "Español (España)", "lang": "es-ES"}],
                 "subs": [{"name": "Español (España)", "lang": "es-ES"},
                          {"name": "Búlgaro", "lang": "bg"}]}
    out = RP._mpd_label_tracks(mpd, announced)
    assert "<Label>Inglés - Original</Label>" in out
    assert "<Label>Inglés - Descripción de audio</Label>" in out
    assert out.count('lang="de"') == 1 and "<Label>de</Label>" not in out
    assert "<Label>Español (España) (forzada)</Label>" in out
    assert "<Label>Búlgaro</Label>" in out
    assert "<Label>Subtítol propi</Label>" in out


def test_mpd_label_tracks_escapes_and_keeps_quiet():
    mpd = '<AdaptationSet contentType="audio" lang="nb"><Representation/></AdaptationSet>'
    announced = {"audio": [{"name": "Noruego (bokmål) & <c>", "lang": "nb"}], "subs": []}
    out = RP._mpd_label_tracks(mpd, announced)
    assert "<Label>Noruego (bokmål) &amp; &lt;c&gt;</Label>" in out
    # nothing announced → the manifest rides untouched
    assert RP._mpd_label_tracks(mpd, {"audio": [], "subs": []}) == mpd
