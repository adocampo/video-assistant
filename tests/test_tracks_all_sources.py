"""Hot track swap for every origin, not just the plugin relay.

The contract (owner, 2026-12-15): the web player captures the position, asks
for the new variant (audio/subs) and resumes at the same point (±1 s) — with
Plex copies, local files (the remuxed mp4 relaunched with the chosen track)
and Dispatcharr VOD alike. Where the origin has nothing to switch, no tracks
are announced and the popup simply doesn't offer the change. The relaunch
machinery (start= on the URL for devices, the seek for the browser) already
existed for resume; these tests pin the announcements and the seek-preserving
relaunch per kind, with fake players and no network."""
import json

import pytest
from sqlmodel import Session, col, delete, select

from vass import playback as pb
from vass.db import Library, PlaybackSession, Player, Source, engine


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def track(db):
    """Rows created by a test, deleted again when it ends."""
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
    # play() leaves sessions behind: this file owns them all
    yield
    with Session(engine) as s:
        s.exec(delete(PlaybackSession))
        s.commit()


def _browser(track, name="browser-test"):
    return track(Player(name=name, kind="browser", config_json="{}"))


def _device(track, name="show-test"):
    return track(Player(name=name, kind="techo5",
                        config_json='{"play_service": "esphome.x_play_video", '
                                    '"state_sensor": "sensor.x_video_state"}'))


# --- plex: announced from the item's own streams -----------------------------

def _plex_item(auds, subs):
    return {"kind": "movie", "title": "Pel", "ratingKey": "77",
            "duration": 600000,
            "media": [{"videoCodec": "h264", "audioCodec": "aac", "width": 1280,
                       "parts": [{"id": 1, "key": "/library/parts/1/file.mp4",
                                  "container": "mp4",
                                  "audio_streams": auds,
                                  "subtitle_streams": subs}]}]}


def _plex_lib(track):
    return track(Library(title="plex-test", source_id=0, kind="movie",
                         source_key="1",
                         config_json='{"base": "http://p:32400", '
                                     '"access_token": "tok"}'))


async def test_plex_announces_tracks_with_wire_indices(db, track, monkeypatch):
    lib = _plex_lib(track)
    item = _plex_item(
        [{"id": 3, "languageTag": "spa", "default": 1, "codec": "aac"},
         {"id": 4, "languageTag": "eng", "codec": "ac3"}],
        [{"id": 5, "languageTag": "spa", "codec": "subrip"}])

    async def fake_get(base, tok, cid, key):
        return item
    monkeypatch.setattr(pb.plex, "get_item", fake_get)
    br = _browser(track)
    r = await pb.resolve(db, None, {"kind": "plex", "lib_id": lib.id,
                                    "rating_key": "77"}, br)
    tk = r["tracks"]
    # the wire value is the Plex stream id: direct play and the proxy both
    # understand it (the card's language values keep working untouched)
    assert [a["index"] for a in tk["audio"]] == ["3", "4"]
    assert tk["audio"][0]["default"] and tk["audio"][0]["lang"] == "spa"
    assert [s["index"] for s in tk["subs"]] == ["5"]


async def test_plex_single_audio_without_subs_announces_nothing(db, track,
                                                               monkeypatch):
    # nothing to switch: the popup must not even appear
    lib = _plex_lib(track)
    item = _plex_item([{"id": 3, "languageTag": "spa", "default": 1}], [])

    async def fake_get(base, tok, cid, key):
        return item
    monkeypatch.setattr(pb.plex, "get_item", fake_get)
    br = _browser(track)
    r = await pb.resolve(db, None, {"kind": "plex", "lib_id": lib.id,
                                    "rating_key": "77"}, br)
    assert "tracks" not in r


async def test_plex_direct_play_selects_audio_by_stream_id(db, track,
                                                           monkeypatch):
    # the bar's popup asks by stream id; direct play rides it as audioStreamID
    lib = _plex_lib(track)
    item = _plex_item(
        [{"id": 3, "languageTag": "spa", "default": 1, "codec": "aac"},
         {"id": 4, "languageTag": "eng", "codec": "aac"}], [])

    async def fake_get(base, tok, cid, key):
        return item
    monkeypatch.setattr(pb.plex, "get_item", fake_get)
    monkeypatch.setattr(pb.players, "can_direct_play", lambda p, m: True)
    monkeypatch.setattr(pb.players, "container_ok", lambda p, c: True)
    br = _browser(track)
    r = await pb.resolve(db, None, {"kind": "plex", "lib_id": lib.id,
                                    "rating_key": "77"}, br, audio="4")
    assert r["via"] == "direct"
    assert "audioStreamID=4" in r["url"]


def test_proxy_pick_audio_accepts_stream_id():
    from vass.transcode import core as tcore
    streams = [{"streamType": tcore.AUD, "id": 3, "languageTag": "spa"},
               {"streamType": tcore.AUD, "id": 4, "languageTag": "eng"}]
    s, exact = tcore.pick_audio(streams, "4")
    assert s["id"] == 4 and exact
    # language values (the card's) still win when they aren't an id
    s, _ = tcore.pick_audio(streams, "eng")
    assert s["id"] == 4


# --- files: announced from ffprobe --------------------------------------------

async def test_file_announces_tracks(db, track, monkeypatch, tmp_path):
    (tmp_path / "movie.mkv").write_bytes(b"x")
    src = track(Source(kind="local", name="fs-test",
                       config_json=json.dumps({"path": str(tmp_path)})))
    monkeypatch.setattr(pb, "probe_av", lambda p: {
        "duration": 100.0, "video": "h264", "audio": ["aac"], "container": "mp4"})
    monkeypatch.setattr("vass.preheat._probe_auds", lambda p: [
        {"aindex": 0, "index": 1, "codec": "aac", "languageTag": "spa",
         "channels": 2, "title": "", "default": 1},
        {"aindex": 1, "index": 2, "codec": "ac3", "languageTag": "eng",
         "channels": 6, "title": "", "default": 0}])
    monkeypatch.setattr("vass.preheat._probe_subs", lambda p: {"duration": 100, "subs": [
        {"id": "fdeadbeef", "index": 3, "languageTag": "spa",
         "codec": "subrip", "forced": 0}]})
    br = _browser(track)
    r = await pb.resolve(db, None, {"kind": "file", "src_id": src.id,
                                    "path": "movie.mkv"}, br)
    tk = r["tracks"]
    # audio rides the relative audio index, subs the synthetic id: the very
    # values _resolve_file already understands (the card sends the same ones)
    assert [a["index"] for a in tk["audio"]] == ["0", "1"]
    assert [s["index"] for s in tk["subs"]] == ["fdeadbeef"]


# --- Dispatcharr VOD: announced from the probe, subs carry their sidecar -------

async def test_darrvod_announces_tracks_with_sidecar_vtt(db, track, monkeypatch):
    src = track(Source(kind="dispatcharr", name="darr-test",
                       config_json='{"url": "http://d:80", "token": "t"}'))

    async def fake_probe(db, s, ctype, uuid):
        return {"duration_s": 100, "video": {"codec": "h264"},
                "audio": [{"index": 0, "codec": "aac", "languageTag": "spa",
                           "default": True, "channels": 2},
                          {"index": 1, "codec": "eac3", "languageTag": "eng",
                           "default": False, "channels": 6}],
                "subs": [{"id": "2", "codec": "ass", "languageTag": "spa",
                          "default": False, "forced": False}]}
    monkeypatch.setattr(pb.darrvod, "probe", fake_probe)
    br = _browser(track)
    r = await pb.resolve(db, None, {"kind": "darrvod", "src_id": src.id,
                                    "ctype": "movie", "uuid": "u1"}, br)
    tk = r["tracks"]
    assert [a["index"] for a in tk["audio"]] == ["0", "1"]
    sub = tk["subs"][0]
    assert sub["index"] == "2" and sub["lang"] == "spa"
    # in the browser the subtitle rides as a sidecar VTT: the announced track
    # carries its url so the hot swap can mount it (the card's own recipe)
    assert sub["vtt"] == f"/api/darrvod/{src.id}/subs/movie/u1/0/vtt"


# --- the seek-preserving relaunch ------------------------------------------------

async def test_play_browser_keeps_position_and_announces_tracks(db, track,
                                                                monkeypatch):
    async def fake_resolve(db, request, target, player, audio="", subs="",
                           caps=None, force_proxy=False, start=0):
        return {"url": "http://v/v.mp4", "title": "t", "via": "direct",
                "duration": 600, "tracks": {"audio": [{"index": "4"}],
                                            "subs": []}}
    monkeypatch.setattr(pb, "resolve", fake_resolve)
    br = _browser(track)
    out = await pb.play(db, None, 1, br.id,
                        {"kind": "plex", "lib_id": 1, "rating_key": "77"},
                        audio="4", start=123)
    # the web player gets the position back to seek its <video> there
    assert out["start"] == 123
    assert out["tracks"] == {"audio": [{"index": "4"}], "subs": []}
    sess = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == br.id).order_by(
        col(PlaybackSession.id).desc())).first()
    assert sess.position_s == 123
    assert json.loads(sess.tracks_json) == {"audio": [{"index": "4"}],
                                            "subs": []}
    assert sess.audio == "4"


async def test_play_device_relaunches_cut_at_the_position(db, track, monkeypatch):
    # dumb device: the same target comes back cut with start= (the oven or
    # the remux make the jump), so the new track sounds from where we were
    launched = []

    async def capture(player, url, title, thumb="", duration=0):
        launched.append(url)

    async def fake_resolve(db, request, target, player, audio="", subs="",
                           caps=None, force_proxy=False, start=0):
        return {"url": "http://v/files/1/movie.mkv", "title": "t",
                "via": "file", "duration": 600,
                "tracks": {"audio": [{"index": "1"}], "subs": []}}
    monkeypatch.setattr(pb, "resolve", fake_resolve)
    monkeypatch.setattr(pb, "_launch_on_ha", capture)
    monkeypatch.setattr(pb.ha, "ha_url", lambda: "http://ha:8123")
    monkeypatch.setattr(pb.ha, "ha_token", lambda: "tok")
    dev = _device(track)
    out = await pb.play(db, None, 1, dev.id,
                        {"kind": "file", "src_id": 1, "path": "movie.mkv"},
                        audio="1", start=300)
    assert out["ok"]
    assert "start=300" in launched[0]
    assert "stream=aa" in launched[0]      # the remux carries the cut
    sess = db.exec(select(PlaybackSession).where(
        PlaybackSession.player_id == dev.id).order_by(
        col(PlaybackSession.id).desc())).first()
    assert sess.position_s == 300
    assert json.loads(sess.tracks_json)["audio"][0]["index"] == "1"


async def test_now_echoes_the_session_tracks(db, track, monkeypatch):
    # a playback launched elsewhere (voice, another browser) still gets the
    # popup: the live session carries the announced tracks and the choice
    monkeypatch.setattr(pb.ha, "ha_url", lambda: None)
    dev = _device(track)
    track(PlaybackSession(user_id=1, player_id=dev.id, item_ref="plex:x",
                          title="t", state="playing",
                          stream_url="http://v/v.mp4", duration_s=600,
                          tracks_json=json.dumps(
                              {"audio": [{"index": "3"}], "subs": []}),
                          audio="3", subs="none"))
    entries = await pb.now_playing(db)
    e = next(x for x in entries if x["id"] == dev.id)
    assert e["tracks"] == {"audio": [{"index": "3"}], "subs": []}
    assert e["audio"] == "3" and e["subs"] == "none"
