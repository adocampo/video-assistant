"""End-to-end of the Dispatcharr VOD relay against a fake Dispatcharr.

The owner's P0 (2026-12-15): no Dispatcharr VOD played. The live culprit was
upstream (the VOD provider answers Dispatcharr 403 and its proxy turns that
into a 500) — but the oven made it look like a vass bug: ffmpeg died at the
first open and the player got a silent 200 with zero bytes, no error, no log
in the UI. These tests pin both halves of the contract with a real ffmpeg and
a real HTTP server, no network:

* a healthy upstream streams — plain, and with an audio track chosen (the
  hot-swap relaunch shape: oven=1 + aindex);
* a dead upstream fails loudly: 502 on the oven branch (the old silent empty
  200 is the regression this file exists to prevent) and on the direct one.
"""
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from vass.db import Source, engine
from vass.routers import playback as RP

# the copy: 2 s of testsrc, audio 0 = audible 440 Hz sine (spa), audio 1 =
# silence (eng) so the chosen track is provable by measuring the oven output
MKV = "darrvod-test.mkv"


def _make_mkv(path):
    srt = path.with_suffix(".srt")
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhola\n\n")
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:duration=2",
         "-i", str(srt),
         "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
         "-c:a", "aac", "-c:s", "srt",
         "-metadata:s:a:0", "language=spa", "-metadata:s:a:1", "language=eng",
         "-shortest", str(path)],
        capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode()


@pytest.fixture(scope="module")
def mkv(tmp_path_factory):
    p = tmp_path_factory.mktemp("darrvod") / MKV
    _make_mkv(p)
    return p.read_bytes()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if getattr(self.server, "dead", False):
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/proxy/vod/"):
            data = self.server.media
            self.send_response(200)
            self.send_header("Content-Type", "video/x-matroska")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):       # quiet tests
        pass


@pytest.fixture(scope="module")
def darr_server(mkv):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.media = mkv
    srv.dead = False
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def src(db, darr_server):
    s = Source(kind="dispatcharr", name="darr-relay-test",
               config_json=json.dumps(
                   {"url": f"http://127.0.0.1:{darr_server.server_port}",
                    "token": "t"}))
    db.add(s)
    db.commit()
    db.refresh(s)
    yield s
    db.delete(s)
    db.commit()


_req = SimpleNamespace(headers={})


async def _drain(resp):
    return b"".join([c async for c in resp.body_iterator])


def _mean_volume(data):
    """dB of the audio the oven actually produced: proves which track rode."""
    import tempfile
    import os
    fd, p = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    try:
        with open(p, "wb") as f:
            f.write(data)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-i", p,
                            "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, timeout=60)
        for ln in r.stderr.decode(errors="replace").splitlines():
            if "mean_volume" in ln:
                return float(ln.split("mean_volume:")[1].strip().split()[0])
    finally:
        os.unlink(p)
    raise AssertionError("no mean_volume in volumedetect output")


# --- a healthy upstream streams ------------------------------------------------

async def test_direct_play_streams_the_copy(db, src):
    # no oven params, no Range: the relay proxies the MKV as-is (direct)
    resp = await RP.serve_darrvod(src.id, "movie", "u1", _req, db=db)
    data = await _drain(resp)
    assert resp.status_code == 200
    assert len(data) > 1000 and data[:4] == b"\x1a\x45\xdf\xa3"   # MKV magic


async def test_oven_streams_without_track_selection(db, src):
    # the browser shape for a copy whose audio it can't decode: oven+fmp4
    resp = await RP.serve_darrvod(src.id, "movie", "u1", _req,
                                  dur=2, norm=1, oven=1, fmp4=1,
                                  ab="192k", db=db)
    data = await _drain(resp)
    assert len(data) > 1000
    assert data[4:8] == b"ftyp"                    # fragmented mp4
    # nothing chosen: the first track sounds (the 440 Hz sine)
    assert _mean_volume(data) > -40


async def test_oven_streams_with_audio_selection(db, src):
    # the hot swap relaunch: same target with aindex=1 — the silent track
    # must be the one that rides, proving the selection reached ffmpeg
    resp = await RP.serve_darrvod(src.id, "movie", "u1", _req,
                                  dur=2, norm=1, oven=1, fmp4=1,
                                  ab="192k", aindex=1, db=db)
    data = await _drain(resp)
    assert len(data) > 1000
    assert data[4:8] == b"ftyp"
    assert _mean_volume(data) < -70                # silence, not the sine


async def test_oven_streams_on_a_dumb_device(db, src):
    # TS output (no fmp4): what the Show/Panel eat
    resp = await RP.serve_darrvod(src.id, "movie", "u1", _req,
                                  dur=2, norm=1, oven=1, ab="192k", db=db)
    data = await _drain(resp)
    assert len(data) > 1000
    assert data[0] == 0x47                         # TS sync byte


# --- a dead upstream fails loudly -----------------------------------------------

async def test_dead_proxy_oven_is_502_not_an_empty_200(db, src, darr_server):
    # THE regression: provider 403 → Dispatcharr 500. The oven used to answer
    # 200 with zero bytes (the player just sits there, nothing plays, nothing
    # says why). Now the preflight gate turns it into a clear 502.
    darr_server.dead = True
    try:
        with pytest.raises(HTTPException) as e:
            await RP.serve_darrvod(src.id, "movie", "u1", _req,
                                   dur=2, norm=1, oven=1, fmp4=1,
                                   ab="192k", db=db)
        assert e.value.status_code == 502
    finally:
        darr_server.dead = False


async def test_dead_proxy_direct_is_502(db, src, darr_server):
    darr_server.dead = True
    try:
        with pytest.raises(HTTPException) as e:
            await RP.serve_darrvod(src.id, "movie", "u1", _req, db=db)
        assert e.value.status_code == 502
    finally:
        darr_server.dead = False


async def test_unreachable_dispatcharr_oven_is_502(db):
    s = Source(kind="dispatcharr", name="darr-dead-test",
               config_json='{"url": "http://127.0.0.1:9", "token": "t"}')
    db.add(s)
    db.commit()
    db.refresh(s)
    try:
        with pytest.raises(HTTPException) as e:
            await RP.serve_darrvod(s.id, "movie", "u1", _req,
                                   dur=2, norm=1, oven=1, fmp4=1, db=db)
        assert e.value.status_code == 502
    finally:
        db.delete(s)
        db.commit()
