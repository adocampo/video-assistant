"""Lo que un resolve de plugin anuncia viaja hasta el aparato y hasta el popup.

El contrato (owner, 2026-12-15): cuando el `resolve` de un plugin trae
`title`/`thumbnail`/`duration`, el flujo de play los reenvía — el Echo y el
Panel miran la ficha del contenido, no un «YouTube video» genérico. Y cuando
anuncia pistas (`audio`/`subs`), el popup las lista pase lo que pase: en HLS
manda lo que anuncia el master (es lo que el relay puede cambiar), el anuncio
del resolve rellena huecos (sidecar VTT); en un fichero VOD el anuncio es
toda la oferta. Sin anuncio no hay inventos. Todo con registry y sonda
falsos, sin red."""
import json
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, delete, select

from vass import playback as pb
from vass.db import PlaybackSession, Player, engine


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def track(db):
    made = []

    def add(obj):
        db.add(obj)
        db.commit()
        db.refresh(obj)
        made.append(obj)
        return obj
    yield add
    for o in reversed(made):
        db.delete(o)
    db.commit()


@pytest.fixture(autouse=True)
def _clean_sessions():
    yield
    with Session(engine) as s:
        s.exec(delete(PlaybackSession))
        s.commit()


class FakeRegistry:
    """Un registry de juguete: un proveedor que resuelve a lo que diga el test."""

    def __init__(self, result):
        self.result = result

    async def resolve(self, provider, ref):
        return dict(self.result)


def _fake_reg(monkeypatch, result):
    import vass.plugins as VP
    reg = FakeRegistry(result)
    monkeypatch.setattr(VP, "registry", reg)
    return reg


def _device(track, name="meta-show"):
    return track(Player(name=name, kind="techo5",
                        config_json='{"play_service": "esphome.x_play_video", '
                                    '"state_sensor": "sensor.x_video_state"}'))


# --- la ficha anunciada -------------------------------------------------------

def test_announced_meta_precedence():
    # the resolve's own announcement wins; the row fills the gaps; the ref is
    # the last resort — never an empty card
    t, th, d = pb._announced_meta({"title": "El vídeo", "thumbnail": "http://i/t.jpg",
                                   "duration": 95},
                                  {"title": "Fila", "poster": "http://i/p.jpg",
                                   "duration": 60}, "yt:x")
    assert (t, th, d) == ("El vídeo", "http://i/t.jpg", 95)
    t, th, d = pb._announced_meta({}, {"title": "Fila", "duration": 60}, "yt:x")
    assert (t, th, d) == ("Fila", "", 60)
    t, th, d = pb._announced_meta({"duration_ms": 90500}, {}, "yt:x")
    assert (t, th, d) == ("yt:x", "", 90)
    # thumb aliases: thumb/poster on the resolve, poster on the row
    _, th, _ = pb._announced_meta({"thumb": "a"}, {}, "r")
    assert th == "a"
    _, th, _ = pb._announced_meta({}, {"poster": "b"}, "r")
    assert th == "b"


def test_announced_tracks_shape_and_indices():
    r = {"audio": [{"name": "Castellano", "language": "spa", "default": True},
                   {"name": "Inglés", "lang": "eng"}],
         "subs": [{"name": "ES", "lang": "spa", "vtt": "/subs/0.vtt"}]}
    t = pb._announced_tracks(r)
    assert [a["index"] for a in t["audio"]] == [0, 1]
    assert t["audio"][0]["lang"] == "spa" and t["audio"][0]["default"]
    assert t["audio"][1]["lang"] == "eng" and not t["audio"][1]["default"]
    assert t["subs"][0]["vtt"] == "/subs/0.vtt"
    assert pb._announced_tracks({}) is None
    assert pb._announced_tracks({"audio": ["basura"]}) is None  # dicts only


@pytest.mark.asyncio
async def test_resolve_plugin_forwards_the_card(monkeypatch):
    # a plugin VOD whose resolve announces the whole ficha: the play flow
    # carries title, art and duration on (the device's card, the bar's poster)
    _fake_reg(monkeypatch, {
        "url": "http://origin/video.mp4",
        "title": "Charisteas — el mejor de los mediocres",
        "thumbnail": "http://i/thumb.jpg", "duration": 742,
    })
    r = await pb._resolve_plugin(None, {"provider": "youtube", "ref": "yt:x",
                                        "title": "Fila vieja", "duration": 1},
                                 Player(name="b", kind="browser", config_json="{}"))
    assert r["title"] == "Charisteas — el mejor de los mediocres"
    assert r["thumb"] == "http://i/thumb.jpg"
    assert r["duration"] == 742
    assert r["via"] == "plugin"


@pytest.mark.asyncio
async def test_resolve_plugin_announced_tracks_on_a_vod_file(monkeypatch):
    # no master to probe: the resolve's {audio, subs} is the whole offer, and
    # it rides back to /now through the token too
    _fake_reg(monkeypatch, {
        "url": "http://origin/video.mp4",
        "subs": [{"name": "ES", "lang": "spa", "vtt": "/x/0.vtt"}],
    })
    r = await pb._resolve_plugin(None, {"provider": "youtube", "ref": "yt:x"},
                                 Player(name="b", kind="browser", config_json="{}"))
    assert [s["name"] for s in r["tracks"]["subs"]] == ["ES"]
    assert r["tracks"]["subs"][0]["index"] == 0
    tok = pb.relay_token_of(r["url"])
    assert pb.plugin_relay(tok)["tracks"] == r["tracks"]


@pytest.mark.asyncio
async def test_resolve_plugin_hls_probe_wins_per_kind(monkeypatch):
    # the master's announcement is what the relay can actually switch, so it
    # wins; the resolve's sidecar subs fill the gap the master leaves
    _fake_reg(monkeypatch, {
        "url": "http://origin/live.m3u8",
        "audio": [{"name": "Inventada", "lang": "eng"}],
        "subs": [{"name": "Sidecar", "lang": "spa", "vtt": "/s.vtt"}],
    })

    async def fake_probe(url, headers):
        return {"tracks": {"audio": [{"name": "Castellano", "lang": "spa",
                                      "index": 0}], "subs": []},
                "dvr": 7200}
    monkeypatch.setattr(pb, "probe_master", fake_probe)
    r = await pb._resolve_plugin(None, {"provider": "va_tve", "ref": "live:1"},
                                 Player(name="b", kind="browser", config_json="{}"))
    assert [a["name"] for a in r["tracks"]["audio"]] == ["Castellano"]
    assert [s["name"] for s in r["tracks"]["subs"]] == ["Sidecar"]
    assert r["dvr_seconds"] == 7200


@pytest.mark.asyncio
async def test_resolve_plugin_vod_announces_duration_not_dvr(monkeypatch):
    # a finished program: the window is the whole thing, not a rewind window.
    # The bar gets a real duration (the owner's frozen 20:24/20:24 was the
    # dvr clock posing as one) and the popup no longer offers «from the
    # beginning» over a VOD. The plugin's own duration still wins.
    async def fake_probe(url, headers):
        return {"tracks": None, "dvr": 1224, "vod": True}
    monkeypatch.setattr(pb, "probe_master", fake_probe)
    br = Player(name="b", kind="browser", config_json="{}")
    _fake_reg(monkeypatch, {"url": "http://o/vod.m3u8"})
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br)
    assert r["duration"] == 1224 and "dvr_seconds" not in r
    _fake_reg(monkeypatch, {"url": "http://o/vod.m3u8", "duration": 1200})
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br)
    assert r["duration"] == 1200 and "dvr_seconds" not in r


@pytest.mark.asyncio
async def test_resolve_plugin_sidecar_vtt_rides_the_relay(monkeypatch):
    # the plugin's sidecar VTT goes through the relay: same origin as the
    # stream, the plugin's headers applied — CORS never eats the subtitles.
    # A core-relative url (the Dispatcharr recipe) rides untouched.
    br = Player(name="b", kind="browser", config_json="{}")
    _fake_reg(monkeypatch, {
        "url": "http://o/v.mp4",
        "subs": [{"name": "ES", "lang": "spa", "vtt": "http://o/subs/es.vtt"}],
    })
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br)
    vtt = r["tracks"]["subs"][0]["vtt"]
    tok = pb.relay_token_of(r["url"])
    assert vtt.startswith(f"/play/plugin/{tok}/seg.vtt?u=")
    assert pb._plugin_unb64u(vtt.split("u=")[1]) == "http://o/subs/es.vtt"
    # and the token's copy (what /now echoes) carries the routed url too
    assert pb.plugin_relay(tok)["tracks"]["subs"][0]["vtt"] == vtt
    _fake_reg(monkeypatch, {
        "url": "http://o/v.mp4", "subs": [{"vtt": "/api/darrvod/x.vtt"}],
    })
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br)
    assert r["tracks"]["subs"][0]["vtt"] == "/api/darrvod/x.vtt"


@pytest.mark.asyncio
async def test_resolve_plugin_start_semantics(monkeypatch):
    # HLS: start counts back from the edge, capped to the DVR window, and the
    # relay cuts (startTrimmed). VOD file: the start rides back for the
    # browser to seek there — the hot swap keeps its position either way.
    async def fake_probe(url, headers):
        return {"tracks": None, "dvr": 60}
    monkeypatch.setattr(pb, "probe_master", fake_probe)
    _fake_reg(monkeypatch, {"url": "http://o/live.m3u8"})
    br = Player(name="b", kind="browser", config_json="{}")
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br, start=300)
    assert r.get("startTrimmed") and "start" not in r
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br, start=90)
    assert r.get("startTrimmed")            # capped to the window, no echo
    tok = pb.relay_token_of(r["url"])
    assert pb.plugin_relay(tok)["start"] == 60
    _fake_reg(monkeypatch, {"url": "http://o/v.mp4"})
    r = await pb._resolve_plugin(None, {"provider": "p", "ref": "r"}, br, start=300)
    assert r["start"] == 300 and not r.get("startTrimmed")


# --- play(): la sesión lleva la ficha y las pistas -----------------------------

@pytest.mark.asyncio
async def test_play_plugin_session_carries_card_and_tracks(db, track, monkeypatch):
    launched = []

    async def capture(player, url, title, thumb="", duration=0):
        launched.append((url, title, thumb, duration))
    _fake_reg(monkeypatch, {"url": "http://o/v.mp4", "title": "El vídeo",
                            "thumbnail": "http://i/t.jpg", "duration": 742,
                            "subs": [{"name": "ES", "lang": "spa"}]})
    monkeypatch.setattr(pb, "_launch_on_ha", capture)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    dev = _device(track)
    out = await pb.play(db, None, 1, dev.id,
                        {"kind": "plugin", "provider": "youtube", "ref": "yt:x"})
    assert out["title"] == "El vídeo"
    assert out["tracks"]["subs"][0]["name"] == "ES"
    # the dumb device hears the content's own title (not «YouTube video»)
    assert launched[0][1] == "El vídeo"
    sess = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == dev.id).order_by(
        col(PlaybackSession.id).desc())).first()
    assert sess.thumb == "http://i/t.jpg"
    assert sess.duration_s == 742
    assert json.loads(sess.tracks_json)["subs"][0]["name"] == "ES"


@pytest.mark.asyncio
async def test_play_plugin_vod_echoes_start_for_the_browser(db, track, monkeypatch):
    # the hot swap relaunches the same VOD target with start = where we were:
    # the web player seeks its <video> there (position preserved)
    _fake_reg(monkeypatch, {"url": "http://o/v.mp4", "title": "V"})
    br = track(Player(name="br-meta", kind="browser", config_json="{}"))
    out = await pb.play(db, None, 1, br.id,
                        {"kind": "plugin", "provider": "youtube", "ref": "yt:x"},
                        subs="0", start=123)
    assert out["start"] == 123
    sess = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == br.id).order_by(
        col(PlaybackSession.id).desc())).first()
    assert sess.position_s == 123 and sess.subs == "0"


@pytest.mark.asyncio
async def test_now_echoes_announced_tracks_for_a_relay_session(db, track, monkeypatch):
    # a plugin VOD (no HLS probe): the token carries the resolve's announcement
    # and /now paints the popup from it — the relay branch no longer swallows
    # the session's copy
    monkeypatch.setattr(pb.ha, "ha_url", lambda: None)
    tok = pb._plugin_token("http://o/v.mp4", {})
    pb._plugin_tokens[tok]["tracks"] = {"audio": [], "subs": [{"index": 0}]}
    dev = _device(track, name="now-meta")
    track(PlaybackSession(user_id=1, player_id=dev.id, item_ref="plugin:x",
                          title="t", state="playing",
                          stream_url=f"http://v/play/plugin/{tok}",
                          duration_s=600, subs="0"))
    entries = await pb.now_playing(db)
    e = next(x for x in entries if x["id"] == dev.id)
    assert e["tracks"] == {"audio": [], "subs": [{"index": 0}]}
    assert e["subs"] == "0"


@pytest.mark.asyncio
async def test_now_hides_the_dvr_window_of_a_vod(db, track, monkeypatch):
    # a VOD's window is the whole program: echoing it as dvr_seconds hands
    # the bar a frozen dvr/dvr clock over the real position (the owner's
    # 20:24/20:24 on the Panel). The token knows it's VOD; /now says nothing
    # about DVR and the bar paints the session's duration and position.
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    async def states(*a, **k):
        return [{"entity_id": "sensor.x_video_state", "state": "playing"}]
    monkeypatch.setattr(pb.ha, "get_states", states)
    tok = pb._plugin_token("http://o/vod.m3u8", {})
    pb._plugin_tokens[tok].update({"dvr": 1224, "vod": True})
    dev = _device(track, name="now-vod")
    track(PlaybackSession(user_id=1, player_id=dev.id, item_ref="plugin:x",
                          title="t", state="playing",
                          stream_url=f"http://v/play/plugin/{tok}",
                          duration_s=1224))
    entries = await pb.now_playing(db)
    e = next(x for x in entries if x["id"] == dev.id)
    assert e["dvr_seconds"] == 0
    assert e["duration"] == 1224


@pytest.mark.asyncio
async def test_now_falls_back_to_the_session_when_the_token_says_nothing(
        db, track, monkeypatch):
    # expired token (or a play started before the restart): the session's
    # tracks_json still answers — the popup doesn't go blind on a stale token
    monkeypatch.setattr(pb.ha, "ha_url", lambda: None)
    dev = _device(track, name="now-fallback")
    track(PlaybackSession(user_id=1, player_id=dev.id, item_ref="plugin:x",
                          title="t", state="playing",
                          stream_url="http://v/play/plugin/expired",
                          duration_s=600,
                          tracks_json=json.dumps({"audio": [], "subs": [{"index": 1}]}),
                          subs="1"))
    entries = await pb.now_playing(db)
    e = next(x for x in entries if x["id"] == dev.id)
    assert e["tracks"] == {"audio": [], "subs": [{"index": 1}]}
    assert e["subs"] == "1"


@pytest.mark.asyncio
async def test_play_media_metadata_carries_the_card(db, track, monkeypatch):
    # the generic media_player door: title + art + duration ride in the
    # metadata so the renderer paints the content's card, not a blank one
    calls = []

    async def capture_call(url, token, domain, service, body):
        calls.append(body)
    monkeypatch.setattr(pb.ha, "call_service", capture_call)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    async def no_states(*a, **k):
        return []
    monkeypatch.setattr(pb.ha, "get_states", no_states)
    await pb._play_media_on("media_player.echo", "http://v/x.mp4", "El vídeo",
                            thumb="http://i/t.jpg", duration=742)
    meta = calls[0]["metadata"]
    assert meta["title"] == "El vídeo"
    assert meta["image_url"] == "http://i/t.jpg"
    assert meta["images"] == [{"url": "http://i/t.jpg"}]
    assert meta["duration"] == 742


# --- seek y start= en ficheros de plugin (el relay del plugin corta ahí) -------

def _plugin_player(track, name="seek-show"):
    return track(Player(name=name, kind="techo5", config_json=json.dumps({
        "play_service": "esphome.x_play_video", "stop_service": "esphome.x_stop_video",
        "state_sensor": "sensor.x_video_state"})))


@pytest.mark.asyncio
async def test_seek_plugin_vod_relaunches_with_start(db, track, monkeypatch):
    # va-yt 0.3.0: media.mp4 acata ?start=N — the relaunch carries start= and
    # serve_plugin forwards it upstream, so the cut happens at the plugin
    calls = []

    async def capture_call(url, token, domain, service, body):
        calls.append((service, body))
    monkeypatch.setattr(pb.ha, "call_service", capture_call)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    tok = pb._plugin_token("http://o/media.mp4", {})     # no dvr: a VOD file
    dev = _plugin_player(track, name="seek-vod")
    track(PlaybackSession(user_id=1, player_id=dev.id,
                          item_ref="plugin:{'kind': 'plugin'}", title="t",
                          state="playing",
                          stream_url=f"http://v/play/plugin/{tok}"))
    await pb._seek_one(db, None, dev, 300)
    assert calls[-1][0] == "x_play_video"
    assert "start=300" in calls[-1][1]["url"]


@pytest.mark.asyncio
async def test_seek_plugin_vod_hls_cuts_the_token(db, track, monkeypatch):
    # va-yt 0.4.4 serves VOD HLS-first: the probe saw ENDLIST → the seek
    # rides the relay's trim (the «from the beginning» cut, pointed
    # forward). The trim counts seconds before the end (the currency the
    # web's hot swap already speaks for these streams), so the token
    # carries duration − position and the relaunched URL is the same one:
    # the playlists come back already cut (serve_plugin answers the m3u8
    # branch before any start= could be forwarded).
    calls = []

    async def capture_call(url, token, domain, service, body):
        calls.append((service, body))
    monkeypatch.setattr(pb.ha, "call_service", capture_call)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    tok = pb._plugin_token("http://o/v.m3u8", {})
    ent = pb.plugin_relay(tok)
    ent["dvr"] = 600                       # the whole program (ENDLIST)
    ent["vod"] = True
    ent["trim"] = {"stale": 1}             # an old «from the beginning» cut
    dev = _plugin_player(track, name="seek-vodhls")
    track(PlaybackSession(user_id=1, player_id=dev.id,
                          item_ref="plugin:{'kind': 'plugin'}", title="t",
                          state="playing",
                          stream_url=f"http://v/play/plugin/{tok}?fmt=m3u8"))
    await pb._seek_one(db, None, dev, 200)
    assert ent["start"] == 400             # 600 − 200: before the end
    assert ent["trim"] == {}               # the new cut anchors fresh
    assert calls[-1][0] == "x_play_video"
    assert calls[-1][1]["url"].endswith(f"/play/plugin/{tok}?fmt=m3u8")
    sess = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == dev.id)).first()
    assert sess.position_s == 200


@pytest.mark.asyncio
async def test_seek_plugin_live_is_refused(db, track):
    # live HLS (no ENDLIST on the origin → no vod flag) rewinds with the DVR
    # trim (the popup's «from the beginning»); a seek has no meaning on it
    tok = pb._plugin_token("http://o/live.m3u8", {})
    pb._plugin_tokens[tok]["dvr"] = 7200
    dev = _plugin_player(track, name="seek-live")
    track(PlaybackSession(user_id=1, player_id=dev.id,
                          item_ref="plugin:{'kind': 'plugin'}", title="t",
                          state="playing",
                          stream_url=f"http://v/play/plugin/{tok}"))
    with pytest.raises(pb.HTTPException) as e:
        await pb._seek_one(db, None, dev, 300)
    assert e.value.status_code == 400


class _FakeProbeOrigin:
    """httpx.AsyncClient answering two fixture streams: a VOD whose variant
    carries PLAYLIST-TYPE:VOD + ENDLIST (YouTube-style) and a rolling live
    without either (RTVE-style)."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        if url.endswith("master.m3u8"):
            text = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nv.m3u8\n"
        elif url.endswith("vod/v.m3u8"):
            text = ("#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-TARGETDURATION:5\n"
                    "#EXT-X-MEDIA-SEQUENCE:0\n"
                    + "".join("#EXTINF:5.0,\ns.ts\n" for _ in range(10))
                    + "#EXT-X-ENDLIST\n")
        elif url.endswith("live/v.m3u8"):
            text = ("#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXT-X-MEDIA-SEQUENCE:100\n"
                    + "".join("#EXTINF:5.0,\ns.ts\n" for _ in range(10)))
        else:
            return SimpleNamespace(status_code=404, text="", url=url)
        return SimpleNamespace(status_code=200, text=text, url=url)


@pytest.mark.asyncio
async def test_probe_master_flags_vod_on_the_origin(monkeypatch):
    # ENDLIST / PLAYLIST-TYPE:VOD on the origin's first variant: the whole
    # program is in the playlist → the seek may cut it. A rolling live
    # window doesn't get the flag and keeps its honest refusal.
    monkeypatch.setattr(pb.httpx, "AsyncClient", _FakeProbeOrigin)
    info = await pb.probe_master("http://o/vod/master.m3u8", {})
    assert info["vod"] and info["dvr"] == 50
    info = await pb.probe_master("http://o/live/master.m3u8", {})
    assert not info["vod"] and info["dvr"] == 50


@pytest.mark.asyncio
async def test_play_plugin_device_url_is_cut_at_start(db, track, monkeypatch):
    # resume / hot swap on a dumb device: the launched URL carries start=
    launched = []

    async def capture(player, url, title, thumb="", duration=0):
        launched.append(url)
    _fake_reg(monkeypatch, {"url": "http://o/media.mp4", "title": "V"})
    monkeypatch.setattr(pb, "_launch_on_ha", capture)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    dev = _plugin_player(track, name="cut-vod")
    out = await pb.play(db, None, 1, dev.id,
                        {"kind": "plugin", "provider": "youtube", "ref": "yt:x"},
                        start=120)
    assert "start=120" in launched[0]
    assert out["start"] == 120


@pytest.mark.asyncio
async def test_serve_plugin_forwards_start_upstream(monkeypatch):
    from fastapi.testclient import TestClient
    from vass.server import app
    from vass.routers import playback as RP
    seen = []

    async def fake_pipe(url, headers, request):
        seen.append(url)
        return RP.Response(status_code=200)
    monkeypatch.setattr(RP, "_plugin_pipe", fake_pipe)
    tok = pb._plugin_token("http://o/media.mp4?tok=abc", {})
    c = TestClient(app)
    r = c.get(f"/play/plugin/{tok}?start=42")
    assert r.status_code == 200
    assert "start=42" in seen[0] and "tok=abc" in seen[0]
    # without start the upstream URL goes out untouched
    r = c.get(f"/play/plugin/{tok}")
    assert seen[1] == "http://o/media.mp4?tok=abc"
