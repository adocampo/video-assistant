"""El relay de plugins: pistas anunciadas, recorte del DVR y forzado de
rendition. Todo con masters fixture (RTVE-style), sin red."""
import re
from types import SimpleNamespace

import pytest

from vass import playback as PB
from vass.routers import playback as RP

# master al estilo RTVE: audio muxado DEFAULT sin URI + renditions con URI
# (Original, AD) + grupo de subtítulos con URI para cada idioma
MASTER = """#EXTM3U
#EXT-X-INDEPENDENT-SEGMENTS
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",LANGUAGE="spa",NAME="Castellano",DEFAULT=YES,AUTOSELECT=YES
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",LANGUAGE="egl",NAME="Original",AUTOSELECT=YES,URI="aud_orig.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",LANGUAGE="spa",NAME="Audio Descripcion",URI="aud_ad.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",LANGUAGE="spa",NAME="Castellano",DEFAULT=YES,AUTOSELECT=YES,URI="sub_spa.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",LANGUAGE="eng",NAME="English",URI="sub_eng.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2",AUDIO="audio",SUBTITLES="subs"
v720.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.64001f,mp4a.40.2",AUDIO="audio",SUBTITLES="subs"
v360.m3u8
"""


def media_playlist(seq: int, n: int, dur: float = 5.0) -> str:
    out = ["#EXTM3U", "#EXT-X-TARGETDURATION:5", f"#EXT-X-MEDIA-SEQUENCE:{seq}"]
    for i in range(n):
        out += [f"#EXTINF:{dur},", f"seg{seq + i}.ts"]
    return "\n".join(out) + "\n"


def vod_playlist(seq: int, n: int, dur: float = 5.0) -> str:
    """The same playlist finished: PLAYLIST-TYPE:VOD + ENDLIST (what a VOD
    HLS from YouTube or RTVE answers — the whole program, not a window)."""
    out = ["#EXTM3U", "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-TARGETDURATION:5",
           f"#EXT-X-MEDIA-SEQUENCE:{seq}"]
    for i in range(n):
        out += [f"#EXTINF:{dur},", f"seg{seq + i}.ts"]
    return "\n".join(out + ["#EXT-X-ENDLIST", ""])


# --- parseo de pistas --------------------------------------------------------

def test_parse_master_tracks_names_langs_and_indices():
    t = PB.parse_master_tracks(MASTER)
    assert [a["name"] for a in t["audio"]] == ["Castellano", "Original", "Audio Descripcion"]
    assert [a["lang"] for a in t["audio"]] == ["spa", "egl", "spa"]
    assert [a["index"] for a in t["audio"]] == [0, 1, 2]
    # la muxada (sin URI) se señala como tal: es la DEFAULT del origen
    assert t["audio"][0]["default"] and not t["audio"][0]["uri"]
    assert t["audio"][1]["uri"] and not t["audio"][1]["default"]
    assert [s["lang"] for s in t["subs"]] == ["spa", "eng"]
    assert [s["index"] for s in t["subs"]] == [0, 1]
    assert all(s["uri"] for s in t["subs"])


def test_parse_master_tracks_empty_on_plain_master():
    t = PB.parse_master_tracks("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nv.m3u8\n")
    assert t == {"audio": [], "subs": []}


def test_playlist_window_sums_extinf():
    assert PB.playlist_window_seconds(media_playlist(100, 10)) == 50
    assert PB.playlist_window_seconds(MASTER) == 0


def test_relay_token_of():
    assert PB.relay_token_of("http://h:8099/play/plugin/AbC?fmt=m3u8") == "AbC"
    assert PB.relay_token_of("http://h/play/plugin/XyZ/mp4") == "XyZ"
    assert PB.relay_token_of("http://h/files/1/v.mkv") == ""


# --- recorte DVR -------------------------------------------------------------
# (semantics fixed per COORDINATION-playback-bugs.md §1: `start` counts
# seconds BACK from the live edge, so the cut drops `window − start` seconds
# from the playlist head, and every trimmed snapshot carries EXT-X-START)

def test_trim_anchors_and_rewrites_media_sequence():
    text = media_playlist(100, 10)        # window = 50 s
    anchors: dict = {}
    cut = PB.trim_media_playlist(text, "http://o/v.m3u8", 12, anchors)
    # start=12 → drop 38 s from the head: the segments that fit entirely
    # before the cut fall (7 × 5 s = 35 s), the rest survives
    assert anchors["http://o/v.m3u8"] == 107
    assert "#EXT-X-MEDIA-SEQUENCE:107" in cut
    assert "seg106.ts" not in cut
    assert "seg107.ts" in cut and "seg109.ts" in cut
    assert cut.count("#EXTINF") == 3
    # a trimmed playlist is still live: the start tag keeps players at the cut
    assert "#EXT-X-START:TIME-OFFSET=-12" in cut
    assert cut.index("#EXT-X-START") > cut.index("#EXT-X-MEDIA-SEQUENCE")


def test_trim_start_equal_to_window_starts_at_the_oldest():
    # the popup sends start = dvrSeconds: nothing to drop, but the hint must
    # still land the device at the oldest segment instead of the live edge
    text = media_playlist(100, 10)
    out = PB.trim_media_playlist(text, "u", 50, {})
    assert "seg100.ts" in out and "#EXT-X-MEDIA-SEQUENCE:100" in out
    assert "#EXT-X-START:TIME-OFFSET=-50" in out


def test_trim_start_beyond_window_caps_the_hint():
    # the server caps start to the window, but trim doesn't trust the caller
    out = PB.trim_media_playlist(media_playlist(0, 10), "u", 60, {})
    assert "#EXT-X-START:TIME-OFFSET=-50" in out


def test_trim_never_leaves_an_empty_playlist():
    # start=1 → drop 49 s: nine segments fit before the cut, the last stays
    cut = PB.trim_media_playlist(media_playlist(100, 10), "u", 1, {})
    assert cut.count("#EXTINF") == 1 and "seg109.ts" in cut


def test_trim_anchor_is_stable_while_the_window_rolls():
    anchors: dict = {}
    PB.trim_media_playlist(media_playlist(100, 10), "u", 12, anchors)
    # la ventana avanzó: cae menos, pero el punto de corte es el mismo
    rolled = PB.trim_media_playlist(media_playlist(101, 10), "u", 12, anchors)
    assert "#EXT-X-MEDIA-SEQUENCE:107" in rolled
    assert "seg106.ts" not in rolled and "seg107.ts" in rolled
    # and when the origin already forgot the cut, the segments stay as they
    # are: only the load-time hint is added
    far = media_playlist(120, 10)
    out = PB.trim_media_playlist(far, "u", 12, anchors)
    assert "seg120.ts" in out and "#EXT-X-START:TIME-OFFSET=-12" in out


def test_trim_noop_without_start_or_on_masters():
    assert PB.trim_media_playlist(media_playlist(0, 4), "u", 0, {}) == \
        media_playlist(0, 4)
    assert PB.trim_media_playlist(MASTER, "u", 30, {}) == MASTER


def test_trim_keeps_keys_and_map_before_the_cut():
    text = ("#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXT-X-MEDIA-SEQUENCE:7\n"
            "#EXT-X-KEY:METHOD=AES-128,URI=\"k.bin\"\n#EXT-X-MAP:URI=\"i.mp4\"\n"
            + "".join(f"#EXTINF:5.0,\ns{i}.ts\n" for i in range(6)))
    # window 30 s, start 12 → drop 18: three segments fall (15 s), s10 on
    cut = PB.trim_media_playlist(text, "u", 12, {})
    assert 'URI="k.bin"' in cut and 'URI="i.mp4"' in cut
    assert "#EXT-X-MEDIA-SEQUENCE:10" in cut and "s9.ts" not in cut


# --- forzado de rendition ----------------------------------------------------

BASE = "http://o/live/"

def _lines(out):
    return [ln for ln in out.splitlines() if ln.strip()]

def _media(out, needle):
    return [ln for ln in _lines(out)
            if "#EXT-X-MEDIA" in ln and needle in ln]

def test_force_uri_audio_drops_the_muxed_line():
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": 1, "subs": None})
    auds = _media(out, "TYPE=AUDIO")
    assert len(auds) == 2                       # la muxada desaparece
    assert "NAME=\"Castellano\"" not in " ".join(auds)
    chosen = _media(out, "NAME=\"Original\"")[0]
    assert "DEFAULT=YES" in chosen and "AUTOSELECT=YES" in chosen
    ad = _media(out, "NAME=\"Audio Descripcion\"")[0]
    assert "DEFAULT=" not in ad                # rival: sin DEFAULT, no gana
    # el grupo sigue referenciado en el STREAM-INF (tiene rendition dentro)
    assert 'AUDIO="audio"' in out


def test_force_muxed_audio_drops_the_renditions():
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": 0, "subs": None})
    auds = _media(out, "TYPE=AUDIO")
    assert len(auds) == 1 and "DEFAULT=YES" in auds[0]
    assert "URI=" not in auds[0]
    # grupo vacío fuera del master: el STREAM-INF no debe cazarlo
    assert 'AUDIO="audio"' not in out
    assert 'SUBTITLES="subs"' in out            # los subs intactos


def test_force_subtitle_drops_rivals():
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": None, "subs": 1})
    subs = _media(out, "TYPE=SUBTITLES")
    assert len(subs) == 1
    assert "NAME=\"English\"" in subs[0] and "DEFAULT=YES" in subs[0]
    # el audio no elegido se queda como estaba (muxada DEFAULT del origen)
    assert len(_media(out, "TYPE=AUDIO")) == 3


def test_subs_none_turns_the_group_off():
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": None, "subs": "none"})
    for ln in _media(out, "TYPE=SUBTITLES"):
        assert "DEFAULT=YES" not in ln and "AUTOSELECT=YES" not in ln


def test_full_master_keeps_every_line_for_the_oven():
    # el horno mp4 mapea streams por índice del master: necesita la lista
    # completa con el DEFAULT forzado, sin retiradas
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": 1, "subs": None},
                          full=True)
    assert len(_media(out, "TYPE=AUDIO")) == 3
    assert "DEFAULT=YES" in _media(out, "NAME=\"Original\"")[0]
    assert "DEFAULT=NO" in _media(out, "NAME=\"Castellano\"")[0]


def test_unknown_selection_touches_nothing():
    out = RP._rewrite_hls(MASTER, BASE, "tok", {"audio": 9, "subs": None})
    assert len(_media(out, "TYPE=AUDIO")) == 3
    assert "DEFAULT=YES" in _media(out, "NAME=\"Castellano\"")[0]


def test_rewritten_uris_go_through_the_relay():
    out = RP._rewrite_hls(MASTER, BASE, "tok", None)
    assert "/play/plugin/tok/seg.m3u8?u=" in out
    assert "v720.m3u8" not in out               # la URI original, relayizada


# --- end-to-end through the relay (COORDINATION-playback-bugs.md §2) ---------
# The rewrite was healthy in isolation; what had to be proven is the whole
# path a track swap takes: fresh token → GET the master the relay serves →
# the requested track is the DEFAULT one and its rivals are gone (a new
# token means a new URL, so no device can be stuck on a cached master).

class _FakeOrigin:
    """httpx.AsyncClient that always answers with the fixture master."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        return SimpleNamespace(status_code=200, text=MASTER, url=url)


async def test_relay_master_forces_the_pick_by_index(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeOrigin)
    url = "http://o/live/master.m3u8"
    tok = PB._plugin_token(url, {}, 1, None)        # «Original», master index
    body = (await RP._plugin_m3u8(url, {}, tok, PB.plugin_relay(tok))).body.decode()
    auds = _media(body, "TYPE=AUDIO")
    assert len(auds) == 2                           # the muxed line is gone
    assert "NAME=\"Castellano\"" not in " ".join(auds)
    assert "DEFAULT=YES" in _media(body, "NAME=\"Original\"")[0]
    assert "/play/plugin/" + tok + "/seg.m3u8?u=" in body   # served by us


async def test_relay_master_forces_the_pick_by_language(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeOrigin)
    url = "http://o/live/master.m3u8"
    tok = PB._plugin_token(url, {}, "egl", None)    # «Original» by language
    body = (await RP._plugin_m3u8(url, {}, tok, PB.plugin_relay(tok))).body.decode()
    auds = _media(body, "TYPE=AUDIO")
    assert len(auds) == 2                           # the muxed line is gone
    assert "NAME=\"Castellano\"" not in " ".join(auds)
    assert "DEFAULT=YES" in _media(body, "NAME=\"Original\"")[0]


async def test_relay_master_without_pick_is_lean(monkeypatch):
    # nobody picked a track: the relay shapes the master like Dispatcharr's
    # (muxed audio only, renditions stripped) so dumb devices and ffmpeg
    # don't drown in the group — that's the deliberate «lean» behavior
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeOrigin)
    url = "http://o/live/master.m3u8"
    tok = PB._plugin_token(url, {}, None, None)
    body = (await RP._plugin_m3u8(url, {}, tok, PB.plugin_relay(tok))).body.decode()
    auds = _media(body, "TYPE=AUDIO")
    assert len(auds) == 1 and "NAME=\"Castellano\"" in auds[0]
    assert "URI=" not in auds[0]


# --- the start cut reaches every playlist the player asks for ----------------
# «Watch from the beginning» failed in the browser because the tag we wrote
# (`EXT-X-START:OFFSET=-n`) is not the spec attribute (`TIME-OFFSET`): hls.js
# parsed nothing and synced to the live edge. The master must carry the hint
# too — hls.js prioritizes the multivariant offset so main, audio and
# subtitle controllers all start at the same point.

def test_with_start_hint_writes_the_spec_attribute():
    out = PB.with_start_hint(media_playlist(10, 4), 8)
    assert "#EXT-X-START:TIME-OFFSET=-8" in out
    assert out.index("#EXT-X-START") > out.index("#EXT-X-MEDIA-SEQUENCE")


def test_with_start_hint_on_a_master_lands_after_the_header():
    out = PB.with_start_hint(MASTER, 600)
    assert "#EXT-X-START:TIME-OFFSET=-600" in out
    assert out.index("#EXT-X-START") < out.index("#EXT-X-MEDIA")


def test_with_start_hint_noop_without_n_or_with_a_tag():
    text = media_playlist(10, 4)
    assert PB.with_start_hint(text, 0) == text
    once = PB.with_start_hint(text, 8)
    assert PB.with_start_hint(once, 9) == once      # never a second tag


class _FakeStream:
    """httpx.AsyncClient answering a fixture stream: master + video variant
    + a subtitle playlist whose window is one segment ahead (RTVE-style)."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        if url.endswith("master.m3u8"):
            text = MASTER
        elif url.endswith("v720.m3u8"):
            text = media_playlist(100, 10)
        elif url.endswith("sub_spa.m3u8"):
            text = media_playlist(101, 10)
        else:
            return SimpleNamespace(status_code=404, text="", url=url)
        return SimpleNamespace(status_code=200, text=text, url=url)


async def test_relay_serves_the_cut_to_every_playlist(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeStream)
    url = "http://o/live/master.m3u8"
    tok = PB._plugin_token(url, {}, None, None)
    ent = PB.plugin_relay(tok)
    ent["start"] = 12                       # window 50 s → drop 38 s
    master = (await RP._plugin_m3u8(url, {}, tok, ent)).body.decode()
    # the master itself can't be cut, but it carries the hint for every
    # controller that loads a rendition behind it
    assert "#EXT-X-START:TIME-OFFSET=-12" in master
    # the variant playlist comes back trimmed: starts at the anchor, and the
    # spec tag lands the player on the cut instead of the edge
    var = (await RP._plugin_m3u8("http://o/live/v720.m3u8", {}, tok, ent)).body.decode()
    assert "#EXT-X-MEDIA-SEQUENCE:107" in var
    assert "#EXT-X-START:TIME-OFFSET=-12" in var
    # segments ride the seg-relay (base64 of the origin URL): the cut one is
    # in, the dropped one is gone
    assert RP._plugin_b64u("http://o/live/seg107.ts") in var
    assert RP._plugin_b64u("http://o/live/seg106.ts") not in var


# --- one cut per token: the renditions anchor to the video's segment ---------
# RTVE keeps video and subtitle segments in one shared sequence space (segment
# N covers the same wall-clock seconds in both), but the subs window sits a
# segment ahead and is fetched at its own moment. If each playlist computed
# its own cut the subtitle head would land a few seconds off the video head
# and the VTT clock would run ahead of the audio (owner report after a hot
# swap). Every playlist whose sequence space contains the token's first cut
# starts at that same absolute segment.

def test_rendition_shares_the_anchors_cut():
    anchors: dict = {}
    PB.trim_media_playlist(media_playlist(100, 10), "http://o/v.m3u8", 12, anchors)
    # the subs window is one segment ahead (RTVE-style): same absolute cut
    subs = PB.trim_media_playlist(media_playlist(101, 10), "http://o/s.m3u8", 12, anchors)
    assert "#EXT-X-MEDIA-SEQUENCE:107" in subs
    assert "seg107.ts" in subs and "seg106.ts" not in subs


def test_rendition_with_its_own_sequence_keeps_its_own_cut():
    anchors: dict = {}
    PB.trim_media_playlist(media_playlist(100, 10), "http://o/v.m3u8", 12, anchors)
    # a rendition whose sn space doesn't contain the shared anchor (its own
    # encoder, sequences from 0): own arithmetic, nothing forced on it
    subs = PB.trim_media_playlist(media_playlist(0, 10), "http://o/s.m3u8", 12, anchors)
    assert "#EXT-X-MEDIA-SEQUENCE:7" in subs


async def test_relay_anchors_video_and_subs_to_the_same_segment(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeStream)
    url = "http://o/live/master.m3u8"
    tok = PB._plugin_token(url, {}, None, None)
    ent = PB.plugin_relay(tok)
    ent["start"] = 12
    await RP._plugin_m3u8(url, {}, tok, ent)
    var = (await RP._plugin_m3u8("http://o/live/v720.m3u8", {}, tok, ent)).body.decode()
    subs = (await RP._plugin_m3u8("http://o/live/sub_spa.m3u8", {}, tok, ent)).body.decode()
    # both served playlists start at the same absolute segment: whatever
    # aligns by position (portal, Safari) lands the subs on the video, not
    # a segment ahead of it
    assert "#EXT-X-MEDIA-SEQUENCE:107" in var
    assert "#EXT-X-MEDIA-SEQUENCE:107" in subs


def test_plugin_oven_hands_the_show_mpegts(monkeypatch):
    # el ffmpeg del Show se hiela en el frame 1 con fMP4 (A/B 16-12: mismo
    # origen, fMP4 congelado 40 s con md5 idéntico; TS avanzando escenas):
    # el horno de plugins saca MPEG-TS como el de darrvod — sin banderitas
    # de mp4 y sin el bsf aac (TS lleva ADTS nativo, mpegtsenc lo escribe)
    from fastapi.testclient import TestClient
    from vass.server import app
    cmds = []

    class FakeProc:
        def __init__(self, cmd):
            cmds.append(cmd)
            self.returncode = None
            self.stdout = self.stderr = self

        async def read(self, n):
            return b""

        def kill(self):
            pass

        async def wait(self):
            return 0

    async def fake_exec(*cmd, **kw):
        return FakeProc(cmd)
    monkeypatch.setattr(RP.asyncio, "create_subprocess_exec", fake_exec)
    tok = PB._plugin_token("http://o/live/master.m3u8", {})
    c = TestClient(app)
    r = c.get(f"/play/plugin/{tok}/mp4")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("video/mp2t")
    cmd = cmds[0]
    assert cmd[cmd.index("-f") + 1] == "mpegts"
    joined = " ".join(cmd)
    assert "movflags" not in joined and "frag_duration" not in joined
    assert "aac_adtstoasc" not in joined
    # the oven still maps one video + the card's audio pick, subs dropped
    assert "0:v:0?" in cmd and "-sn" in cmd
    # HEAD (the add-on's probe) answers with the TS mime too
    rh = c.head(f"/play/plugin/{tok}/mp4")
    assert rh.status_code == 200
    assert rh.headers["content-type"].startswith("video/mp2t")


def test_seg_route_serves_announced_sidecars_on_other_domains(monkeypatch):
    # a plugin's VTT usually lives on its own domain (YouTube's timedtext
    # isn't googlevideo): the resolve announced it, so the relay serves it —
    # anything else outside the stream's domain stays a 403
    from fastapi.testclient import TestClient
    from vass.server import app
    tok = PB._plugin_token("http://o/live/master.m3u8", {})
    c = TestClient(app)
    off = "http://subs.example/es.vtt"
    u = PB._plugin_b64u(off)
    assert c.head(f"/play/plugin/{tok}/seg.vtt?u={u}").status_code == 403
    PB.sidecar_via_relay(tok, off)          # what the resolve's announcement does
    r = c.head(f"/play/plugin/{tok}/seg.vtt?u={u}")
    assert r.status_code == 200
    assert "vtt" in r.headers["content-type"]
    # same-domain urls keep working without any announcement
    same = PB._plugin_b64u("http://cdn.o/es.vtt")
    assert c.head(f"/play/plugin/{tok}/seg.vtt?u={same}").status_code == 200


# --- Pluto-style: master and segments on different domains --------------------
# The master is on ipv4.pluto.tv but the segments and the AES keys live on
# siloh-ns1.plutotv.net: the resolve can't know that CDN, but the master
# names it. Every playlist the relay rewrites registers its URI hosts in the
# session (ent["hosts"]), so the guard lets them through — and a host no
# playlist ever mentioned stays a 403: still not an open proxy.

PLUTO_MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=1280x720
https://siloh-ns1.plutotv.net/live/CineEstelar/index.m3u8
"""

PLUTO_MEDIA = """#EXTM3U
#EXT-X-TARGETDURATION:5
#EXT-X-MEDIA-SEQUENCE:1
#EXT-X-KEY:METHOD=AES-128,URI="https://siloh-ns1.plutotv.net/live/CineEstelar/key.bin"
#EXTINF:5.0,
https://siloh-ns1.plutotv.net/live/CineEstelar/seg1.ts
#EXTINF:5.0,
https://siloh-ns1.plutotv.net/live/CineEstelar/seg2.ts
"""


class _FakePluto:
    """The origin with Pluto's split: master on one domain, variant, segments
    and key on another (siloh). Answers anything — the guard is what's under
    test here, not the origin."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def aclose(self):
        pass

    async def get(self, url, headers=None):
        text = PLUTO_MEDIA if "siloh" in url else PLUTO_MASTER
        return SimpleNamespace(status_code=200, text=text, url=url)

    def build_request(self, method, url, headers=None):
        return (method, url)

    async def send(self, req, stream=False):
        class _Seg:
            status_code = 200
            headers: dict = {}

            async def aiter_bytes(self, n):
                yield b"\x47" * 188 * 8        # a few TS packets

            async def aclose(self):
                pass
        return _Seg()


def test_rewrite_registers_the_hosts_its_uris_name():
    ent: dict = {}
    RP._rewrite_hls(PLUTO_MASTER, "https://ipv4.pluto.tv/live/master.m3u8",
                    "tok", ent)
    assert ent["hosts"] == {"siloh-ns1.plutotv.net"}


def test_host_ok_accepts_the_hosts_the_playlists_named():
    ent = {"url": "https://ipv4.pluto.tv/live/master.m3u8",
           "hosts": {"siloh-ns1.plutotv.net"}}
    assert RP._plugin_host_ok(ent, "https://siloh-ns1.plutotv.net/live/seg.ts")
    assert RP._plugin_host_ok(ent, "https://ipv4.pluto.tv/whatever")   # master's own
    assert not RP._plugin_host_ok(ent, "https://evil.example/seg.ts")  # never named


def test_pluto_split_domain_rides_the_relay_end_to_end(monkeypatch):
    from fastapi.testclient import TestClient
    from vass.server import app
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakePluto)
    tok = PB._plugin_token("https://ipv4.pluto.tv/live/master.m3u8", {})
    c = TestClient(app)
    # the master (the plugin's own url): fine before and after the fix
    master = c.get(f"/play/plugin/{tok}")
    assert master.status_code == 200
    variant = [ln for ln in master.text.splitlines() if ln.startswith("/play/")][0]
    # the variant on the other domain: a 403 before the fix (the guard didn't
    # know siloh), served once the master's rewrite registered its host
    media = c.get(variant)
    assert media.status_code == 200
    seg = [ln for ln in media.text.splitlines() if "/seg.ts" in ln][0]
    key = re.search(r'URI="(/play/[^"]+)"', media.text).group(1)
    r = c.get(seg)
    assert r.status_code == 200 and len(r.content) == 188 * 8
    assert c.get(key).status_code == 200
    # a host that never appeared in any playlist: still a 403 (no open proxy)
    evil = PB._plugin_b64u("https://evil.example/seg.ts")
    assert c.get(f"/play/plugin/{tok}/seg.ts?u={evil}").status_code == 403


# --- the same trim serves a VOD seek (va-yt 0.4.4, HLS-first) -----------------
# The seek stores duration − position in the token (the trim's edge currency,
# what the web's hot swap already sends for these streams); the variant the
# device then reads must start at the position: the segments before it gone,
# the hint landing the player on the cut. «From the beginning» untouched.

def test_playlist_is_vod_reads_the_finished_program_tags():
    assert PB.playlist_is_vod(vod_playlist(0, 4))
    assert PB.playlist_is_vod("#EXTM3U\n#EXT-X-ENDLIST\n")
    assert not PB.playlist_is_vod(media_playlist(100, 10))    # rolling live


class _FakeVodStream:
    """httpx.AsyncClient answering a VOD stream: master + variant with
    PLAYLIST-TYPE:VOD and ENDLIST (50 s, sequences from 0)."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        if url.endswith("master.m3u8"):
            text = MASTER
        elif url.endswith("v720.m3u8"):
            text = vod_playlist(0, 10)
        else:
            return SimpleNamespace(status_code=404, text="", url=url)
        return SimpleNamespace(status_code=200, text=text, url=url)


async def test_relay_cuts_a_vod_hls_at_the_seek_position(monkeypatch):
    monkeypatch.setattr(RP.httpx, "AsyncClient", _FakeVodStream)
    tok = PB._plugin_token("http://o/live/master.m3u8", {}, None, None)
    ent = PB.plugin_relay(tok)
    ent["dvr"] = 50                        # the whole program (ENDLIST)
    ent["vod"] = True
    ent["start"] = 50 - 20                 # seek to 20 s of the 50 s program
    var = (await RP._plugin_m3u8("http://o/live/v720.m3u8", {}, tok,
                                 ent)).body.decode()
    # drop 20 s from the head: seg0..seg3 gone, seg4 on (the rewrite rides
    # the segments through the seg-relay, so they appear b64'd); the hint
    # counts back from the end (30 s) and lands on the same cut
    assert "#EXT-X-MEDIA-SEQUENCE:4" in var
    assert RP._plugin_b64u("http://o/live/seg3.ts") not in var
    assert RP._plugin_b64u("http://o/live/seg4.ts") in var
    assert "#EXT-X-START:TIME-OFFSET=-30" in var
    assert "#EXT-X-ENDLIST" in var         # still a finished program
