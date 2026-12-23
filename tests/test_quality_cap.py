"""The per-player global quality cap (darr_norm.vh) applied to VOD.

The contract (owner, 2026-12-23): the cap only downscales. A source TALLER
than the cap goes through the transcoder to the cap (the scale filter's
min() never upscales); a source shorter or equal is left alone (direct).
Original (vh=0) is no cap at all. These tests pin the routing per origin —
local files, Dispatcharr VOD and Plex — with fake probes and no network.
The webplayer side (Shaka maxHeight) is pinned in test_webplayer_flow.py.
"""
import json

import pytest
from sqlmodel import Session

from vass import playback as pb
from vass.db import Library, Player, Source, engine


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


def _show(track, vh=None):
    """A TECHO5 Show. vh=None keeps the profile default (540 = Smooth); a
    number overrides it (0 = Original)."""
    cfg = {"play_service": "esphome.x_play_video"}
    if vh is not None:
        cfg["darr_norm"] = {"vh": vh}
    return track(Player(name="cap-show", kind="techo5",
                         config_json=json.dumps(cfg)))


def _darr_src(track):
    return track(Source(kind="dispatcharr", name="darr-cap",
                         config_json='{"url": "http://d:80", "token": "t"}'))


def _local_src(track, tmp_path):
    (tmp_path / "movie.mkv").write_bytes(b"x")
    return track(Source(kind="local", name="fs-cap",
                        config_json=json.dumps({"path": str(tmp_path)})))


def _probe(height, width=1920):
    return lambda p: {"duration": 100.0, "video": "h264", "audio": ["aac"],
                      "container": "mkv", "width": width, "height": height,
                      "pix_fmt": "yuv420p"}


# --- files: tall downscales, short / Original go direct ----------------------

async def test_file_tall_source_downscales_to_cap(db, track, monkeypatch,
                                                  tmp_path):
    src = _local_src(track, tmp_path)
    monkeypatch.setattr(pb, "probe_av", _probe(1080))
    show = _show(track)                       # cap 540 (profile default)
    r = await pb.resolve(db, None, {"kind": "file", "src_id": src.id,
                                    "path": "movie.mkv"}, show)
    # 1080p is direct-playable on the Show, but the cap forces the oven to 540
    assert "stream=va" in r["url"]
    assert "h=540" in r["url"]


async def test_file_short_source_stays_direct(db, track, monkeypatch,
                                              tmp_path):
    src = _local_src(track, tmp_path)
    monkeypatch.setattr(pb, "probe_av", _probe(480, width=854))
    show = _show(track)                       # cap 540; 480 is shorter → no touch
    r = await pb.resolve(db, None, {"kind": "file", "src_id": src.id,
                                    "path": "movie.mkv"}, show)
    assert "stream=" not in r["url"]


async def test_file_original_never_caps(db, track, monkeypatch, tmp_path):
    src = _local_src(track, tmp_path)
    monkeypatch.setattr(pb, "probe_av", _probe(1080))
    show = _show(track, vh=0)                 # Original: no cap
    r = await pb.resolve(db, None, {"kind": "file", "src_id": src.id,
                                    "path": "movie.mkv"}, show)
    assert "stream=" not in r["url"]


# --- Dispatcharr VOD: same rule through the probe ----------------------------

def _darr_probe(height, width=1920):
    async def fake_probe(db, s, ctype, uuid):
        return {"duration_s": 100,
                "video": {"codec": "h264", "width": width, "height": height,
                          "pix_fmt": "yuv420p"},
                "audio": [{"index": 0, "codec": "aac", "languageTag": "spa",
                           "default": True, "channels": 2}],
                "subs": []}
    return fake_probe


async def test_darrvod_tall_source_downscales(db, track, monkeypatch):
    src = _darr_src(track)
    monkeypatch.setattr(pb.darrvod, "probe", _darr_probe(1080))
    show = _show(track)                       # cap 540
    r = await pb.resolve(db, None, {"kind": "darrvod", "src_id": src.id,
                                    "ctype": "movie", "uuid": "u1"}, show)
    # h264 is direct on the Show, but the cap forces the oven to 540
    assert "venc=1" in r["url"]
    assert "vh=540" in r["url"]


async def test_darrvod_short_source_stays_direct(db, track, monkeypatch):
    src = _darr_src(track)
    monkeypatch.setattr(pb.darrvod, "probe", _darr_probe(480, width=854))
    show = _show(track)                       # cap 540; 480 shorter → direct
    r = await pb.resolve(db, None, {"kind": "darrvod", "src_id": src.id,
                                    "ctype": "movie", "uuid": "u1"}, show)
    assert "venc" not in r["url"]


# --- Plex: the cap proxies with the cap as the target height ------------------

def _plex_item(height, width=1920):
    return {"kind": "movie", "title": "Pel", "ratingKey": "77",
            "duration": 600000,
            "media": [{"videoCodec": "h264", "audioCodec": "aac",
                       "width": width, "height": height,
                       "parts": [{"id": 1, "key": "/library/parts/1/file.mp4",
                                  "container": "mp4",
                                  "audio_streams": [], "subtitle_streams": []}]}]}


async def test_plex_tall_source_downscales(db, track, monkeypatch):
    lib = track(Library(title="plex-cap", source_id=0, kind="movie",
                         source_key="1",
                         config_json='{"base": "http://p:32400", '
                                     '"access_token": "tok"}'))
    item = _plex_item(1080)

    async def fake_get(base, tok, cid, key):
        return item
    monkeypatch.setattr(pb.plex, "get_item", fake_get)
    show = _show(track)                       # cap 540
    r = await pb.resolve(db, None, {"kind": "plex", "lib_id": lib.id,
                                    "rating_key": "77"}, show)
    # 1080p is direct-playable, but the cap proxies to 540
    assert "maxh=540" in r["url"]


async def test_plex_short_source_stays_direct(db, track, monkeypatch):
    lib = track(Library(title="plex-cap", source_id=0, kind="movie",
                         source_key="1",
                         config_json='{"base": "http://p:32400", '
                                     '"access_token": "tok"}'))
    item = _plex_item(480, width=854)

    async def fake_get(base, tok, cid, key):
        return item
    monkeypatch.setattr(pb.plex, "get_item", fake_get)
    show = _show(track)                       # cap 540; 480 shorter → direct
    r = await pb.resolve(db, None, {"kind": "plex", "lib_id": lib.id,
                                    "rating_key": "77"}, show)
    assert "maxh=" not in r["url"]