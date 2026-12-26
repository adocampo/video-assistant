"""GET /api/discover — the picker home: four sections, each on its own clock.

The contract (COORDINATION-discover-sections.md): cont → nowon → recent →
trending, in that order; a section without source, without data or with a
failure is ABSENT (a broken source never blocks the home); actions are the
payloads the picker already knows how to launch (a play target for the
channel/title, a search query for a trend); and every section is cached so a
warm answer costs nothing. TMDB is mocked; Plex, Dispatcharr and the plugins
are faked at their client boundary."""
import asyncio
import itertools
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel import Session, col, delete

from vass import discover, fslib, metadata, plex as plex_mod
from vass.db import KV, Library, Source, User, WatchState, engine, kv_put
from vass.epg import Airing
from vass.routers import discover as discover_router
from vass.routers import watch as watch_router

_c = itertools.count()


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def _caches(db, monkeypatch):
    # ensure_libs is /api/libraries' business (it would seed virtual VOD
    # libraries from the tests' Dispatcharr sources and leak them)
    monkeypatch.setattr(discover.darrvod, "ensure_libs", lambda db: None)
    discover._mem.clear()
    discover._refreshing.clear()
    discover._darr_locks.clear()
    yield
    discover._mem.clear()
    discover._refreshing.clear()
    discover._darr_locks.clear()
    db.exec(delete(KV).where(col(KV.key).like("discover:trending:%")))
    db.exec(delete(KV).where(col(KV.key).like("darrchans:%")))
    db.commit()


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


def _hm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


# ---- the empty server: no sections at all --------------------------------------

async def test_nothing_configured_no_sections(db, monkeypatch):
    # no history, no TV source, no plugin channels, no libraries, no TMDB key:
    # the honest answer is an empty home, not four empty rows
    monkeypatch.setattr(discover, "_tv_sources", lambda db: [])
    monkeypatch.setattr(discover, "_libraries", lambda db: [])
    monkeypatch.setattr(discover.darrvod, "ensure_libs", lambda db: None)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [])
    assert await discover.sections(db, 424242, f"t{next(_c)}") == []


# ---- cont: the watchlist that already existed ------------------------------------

async def test_cont_maps_resume_rows(db, track, monkeypatch):
    u = track(User(username=f"dc-u-{next(_c)}"))
    lib = track(Library(source_id=0, source_key="1", title="Movies",
                        kind="movie", added=True,
                        config_json=json.dumps({"base": "http://p:32400",
                                                "access_token": "t"})))

    async def boom(*a, **k):
        raise RuntimeError("plex down")
    monkeypatch.setattr(plex_mod, "get_item", boom)
    monkeypatch.setattr(plex_mod, "on_deck", boom)
    track(WatchState(user_id=u.id, item_key=f"plex:{lib.id}:42",
                     kind="movie", title="Dune", position_s=600,
                     duration_s=3000))
    secs = await discover.sections(db, u.id, f"t{next(_c)}")
    assert [s["id"] for s in secs] == ["cont"]
    assert secs[0]["title_key"] == "cont"
    it = secs[0]["items"][0]
    assert it["title"] == "Dune"
    assert it["action"] == {"type": "play", "start": 600,
                            "target": {"kind": "plex", "lib_id": lib.id,
                                       "rating_key": "42"}}
    assert it["progress"] == 0.2
    # the web row keeps its per-card actions (seen / hide): the resume
    # identity travels with the item (extra fields, contract unchanged)
    assert it["item_key"] == f"plex:{lib.id}:42"
    assert it["kind"] == "movie"
    assert it["duration"] == 3000
    # the web opens the full-screen item page (the picker ignores this field)
    assert it["detail"] == {"page": "movie", "lib": lib.id, "key": "42"}


async def test_cont_file_rows_point_at_their_library_page(db, track):
    # a file resume row has no rating key: the card hint encodes the relative
    # path the way the file library does, so the full-screen page opens
    u = track(User(username=f"dc-f-{next(_c)}"))
    src = track(Source(kind="local", name=f"dc-local-{next(_c)}"))
    lib = track(Library(source_id=src.id, source_key="p", title="Pelis",
                        kind="movie", added=True))
    track(WatchState(user_id=u.id, item_key=f"file:{src.id}:peli.mkv",
                     kind="movie", title="Dune", position_s=600,
                     duration_s=3000))
    secs = await discover.sections(db, u.id, f"t{next(_c)}")
    it = next(s for s in secs if s["id"] == "cont")["items"][0]
    assert it["action"]["target"] == {"kind": "file", "src_id": src.id,
                                      "path": "peli.mkv"}
    assert it["detail"] == {"page": "movie", "lib": lib.id,
                            "key": fslib.enc("f", "peli.mkv")}


async def test_cont_absent_when_user_has_no_history(db, track):
    u = track(User(username=f"dc-e-{next(_c)}"))
    assert await discover.sections(db, u.id, f"t{next(_c)}") == []


async def test_resume_row_endpoint_still_wraps_items(db):
    # the refactor kept /api/watch/resume's shape intact
    out = await watch_router.resume_row(lang="es",
                                        user=SimpleNamespace(id=987654),
                                        db=db)
    assert out == {"items": []}


# ---- nowon: what every channel is airing right now ---------------------------------

async def test_nowon_dispatcharr_now(db, track, monkeypatch):
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()

    def air(cid, s, e, title):
        track(Airing(source_id=src.id, channel_id=cid, start=now + s,
                     end=now + e, title=title))
    air(5, -3600, 60, "Primer")            # overlapped: the later start wins
    air(5, -600, 1800, "El Noticiario")
    air(5, -7200, -600, "Ayer")            # already over
    air(6, -60, 60, "Sobremesa")

    async def fake_list(base, tok):
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": 7},
                {"id": 6, "name": "La 2", "number": 2, "logo_id": None}]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    secs = await discover.sections(db, 1, f"t{next(_c)}")
    s = next(s for s in secs if s["id"] == "nowon")
    assert s["title_key"] == "tvnow"
    by_title = {i["title"]: i for i in s["items"]}
    assert set(by_title) == {"El Noticiario", "Sobremesa"}
    n = by_title["El Noticiario"]
    assert n["subtitle"] == f"La 1 · {_hm(now + 1800)}"
    assert n["poster_url"] == f"/api/darr/{src.id}/logo/7"
    assert n["action"] == {"type": "play",
                           "target": {"kind": "darr", "src_id": src.id,
                                      "channel_id": 5}}
    # the web opens the airing's full-screen card (Play on lives inside it)
    assert n["detail"] == {"page": "airing", "src": src.id, "channel": 5,
                           "start": int(now - 600)}
    assert by_title["Sobremesa"]["poster_url"] == ""


async def test_nowon_plugin_prefers_teleonline(db, monkeypatch):
    monkeypatch.setattr(discover, "_tv_sources", lambda db: [])
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "title": "RTVE", "plugin": "va-tve",
         "plugin_id": "va-tve", "media": "tv", "detail": False}])
    end = datetime(2026, 12, 14, 22, 0, tzinfo=timezone(timedelta(hours=1)))
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "title": "La 1 · Telediario",
                 "channel": "La 1", "live": True, "poster": "http://logo/la1.png",
                 "epg": {"now": {"titulo": "Telediario 1",
                                 "inicio": "2026-12-14T21:00:00+01:00",
                                 "fin": end.isoformat()}}},
                {"ref": "vod:9", "title": "Película", "live": False},
                {"title": "sin ref", "live": True}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    tele_end = datetime(2026, 12, 14, 22, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: {
                            "now": {"title": "Telediario 24 h",
                                    "end": tele_end.strftime("%Y-%m-%dT%H:%M:%SZ")},
                            "next": None})
    items = await discover.nowon_items(db, "es")
    assert len(items) == 1        # the VOD item and the ref-less one are out
    it = items[0]
    assert it["title"] == "Telediario 24 h"          # teleonline wins
    assert it["subtitle"] == f"La 1 · {_hm(tele_end.timestamp())}"
    assert it["poster_url"] == "http://logo/la1.png"
    assert it["action"] == {"type": "play",
                            "target": {"kind": "plugin", "provider": "tve_live",
                                       "ref": "live:la-1"}}


async def test_nowon_plugin_falls_back_to_its_own_epg(db, monkeypatch):
    monkeypatch.setattr(discover, "_tv_sources", lambda db: [])
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "media": "tv"}])
    end = datetime(2026, 12, 14, 22, 0, tzinfo=timezone(timedelta(hours=1)))
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "channel": "La 1", "live": True,
                 "epg": {"now": {"titulo": "Telediario 1",
                                 "fin": end.isoformat()}}}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)   # unmapped channel
    items = await discover.nowon_items(db, "es")
    assert items[0]["title"] == "Telediario 1"
    assert items[0]["subtitle"] == f"La 1 · {_hm(end.timestamp())}"


async def test_nowon_absent_without_tv(db, monkeypatch):
    monkeypatch.setattr(discover, "_tv_sources", lambda db: [])
    monkeypatch.setattr(discover.registry, "browsable", lambda: [])
    secs = await discover.sections(db, 1, f"t{next(_c)}")
    assert "nowon" not in [s["id"] for s in secs]


async def test_nowon_sources_split_the_cap_proportionally(db, track, monkeypatch):
    # a big IPTV grid must not erase the plugin channels from the row, and
    # the split must be proportional (owner): 40+5 channels with a cap of
    # 30 is 27/3 — the small source is represented, not handed half the row
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    for cid in range(1, 41):      # 40 channels: past the cap on its own
        track(Airing(source_id=src.id, channel_id=cid, start=now - 60,
                     end=now + 600, title=f"Programa {cid}"))

    async def fake_list(base, tok):
        return [{"id": cid, "name": f"Canal {cid}", "number": cid,
                 "logo_id": None} for cid in range(1, 41)]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "media": "tv"}])
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": f"live:rt{r}", "channel": f"La 1 {r}", "live": True,
                 "epg": {"now": {"titulo": f"Directo {r}",
                                 "fin": "2026-12-14T22:00:00+01:00"}}}
                for r in range(5)]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)
    items = await discover.nowon_items(db, "es")
    assert len(items) == discover._NOWON_CAP
    kinds = [i["action"]["target"]["kind"] for i in items]
    assert kinds.count("plugin") == 3             # 30 · 5/45 → 3 (+1 rounding)
    assert kinds.count("darr") == discover._NOWON_CAP - 3
    # and the plugin's three cards sprinkle across the row (relative
    # positions 0, ⅓, ⅔), they don't clump at its head
    pos = [i for i, k in enumerate(kinds) if k == "plugin"]
    assert pos[0] < 5 and pos[-1] > 15


def test_nowon_quotas_are_proportional():
    # the owner's example: 90+10 channels with a cap of 30 is 27/3 — the
    # small source neither takes half the row nor vanishes from it
    assert discover._nowon_quotas([90, 10], 30) == [27, 3]
    # minimum 1 per source: the tiny one is represented, the big one pays
    assert discover._nowon_quotas([90, 1], 30) == [29, 1]
    assert discover._nowon_quotas([1, 1], 30) == [15, 15]
    # rounding: the seat floor leaves loose goes to the biggest source with
    # channels to spare (40+5 → 26/3 + 1 → 27/3)
    assert discover._nowon_quotas([40, 5], 30) == [27, 3]
    # more sources than slots: everyone keeps the minimum (the cap slices
    # the row later; nobody is silently erased here)
    assert discover._nowon_quotas([1] * 40, 30) == [1] * 40


async def test_nowon_samples_at_random_not_the_head(db, track, monkeypatch):
    # owner: the row always handed out the head of each list — and both lists
    # open with the same channels, so «La 1» rode twice. Each build shuffles
    # its groups: two builds pick different samples, neither is the plain head
    # of the list, and one answer is stable within itself (one built list).
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    for cid in range(1, 41):
        track(Airing(source_id=src.id, channel_id=cid, start=now - 60,
                     end=now + 600, title=f"Programa {cid}"))

    async def fake_list(base, tok):
        return [{"id": cid, "name": f"Canal {cid}", "number": cid,
                 "logo_id": None} for cid in range(1, 41)]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [])
    import random as _rnd
    _rnd.seed(11)
    a = [i["title"] for i in await discover.nowon_items(db, "es")]
    _rnd.seed(22)
    b = [i["title"] for i in await discover.nowon_items(db, "es")]
    head = [f"Programa {c}" for c in range(1, 41)][:len(a)]
    assert len(a) == discover._NOWON_CAP
    assert a != head and b != head        # not always the first ones
    assert a != b                         # re-mixed between builds


async def test_nowon_same_program_on_two_sources_gets_one_slot(db, track,
                                                               monkeypatch):
    # «Telediario» on La 1 (Dispatcharr) and on La 1 (RTVE): one slot in the
    # row, not the same title twice (the owner's «La 1, La 1» duplicate)
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    track(Airing(source_id=src.id, channel_id=5, start=now - 60,
                 end=now + 600, title="Telediario"))

    async def fake_list(base, tok):
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": None}]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "media": "tv"}])
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "channel": "La 1", "live": True,
                 "epg": {"now": {"titulo": "Telediario",
                                 "fin": "2026-12-14T22:00:00+01:00"}}}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)
    items = await discover.nowon_items(db, "es")
    assert [i["title"] for i in items] == ["Telediario"]


async def test_nowon_slow_source_paints_with_the_rest(db, track, monkeypatch,
                                                      caplog):
    # a crawling portal costs the row its own channels, never the section:
    # Dispatcharr answers fast, the plugin hangs past its own clock, and the
    # row still paints with what answered (and the log says who was slow,
    # naming even a mute TimeoutError)
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    track(Airing(source_id=src.id, channel_id=5, start=now - 60,
                 end=now + 600, title="Directo al grano"))

    async def fake_list(base, tok):
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": None}]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "plugin": "RTVE Play", "media": "tv"}])

    async def hang(pid, q, limit, offset=0):
        await asyncio.sleep(30)
    monkeypatch.setattr(discover.registry, "browse", hang)
    monkeypatch.setattr(discover, "_BUDGET_TV_SOURCE", 0.2)
    with caplog.at_level(logging.WARNING, logger="vass.discover"):
        items = await discover.nowon_items(db, "es")
    assert [i["title"] for i in items] == ["Directo al grano"]
    assert "nowon plugin «tve_live» skipped" in caplog.text
    assert "TimeoutError" in caplog.text


async def test_nowon_badges_name_the_broadcaster(db, track, monkeypatch):
    # each nowon card carries who broadcasts it (source + source_name): the
    # web paints the corner badge, the picker ignores the extra fields
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    track(Airing(source_id=src.id, channel_id=5, start=now - 60,
                 end=now + 600, title="Telediario"))

    async def fake_list(base, tok):
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": None}]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", fake_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "title": "RTVE Live", "plugin": "RTVE Play",
         "media": "tv"}])
    end = datetime(2026, 12, 14, 22, 0, tzinfo=timezone(timedelta(hours=1)))
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "channel": "La 1", "live": True,
                 "epg": {"now": {"titulo": "Telediario 1",
                                 "fin": end.isoformat()}}}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)
    by_title = {i["title"]: i for i in await discover.nowon_items(db, "es")}
    assert by_title["Telediario"]["source"] == "dispatcharr"
    assert by_title["Telediario"]["source_name"] == "Dispatcharr"
    assert by_title["Telediario 1"]["source"] == "plugin"
    assert by_title["Telediario 1"]["source_name"] == "RTVE Play"


async def test_darr_token_refresh_is_single_flight(db, track, monkeypatch):
    # the JWT dies every half hour: two builds racing after the same expiry
    # must produce exactly one POST /accounts/token/ — Dispatcharr 429s the
    # loser, and that build used to lose every Dispatcharr channel from its
    # row (seen live 2026-12-14)
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "old"}'))
    refreshes = []

    async def flaky_list(base, tok):
        if tok == "old":
            req = httpx.Request("GET", base)
            raise httpx.HTTPStatusError("401", request=req,
                                        response=httpx.Response(401, request=req))
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": None}]

    async def slow_refresh(cfg):
        refreshes.append(cfg["token"])
        await asyncio.sleep(0.05)           # widen the race window
        return "new", {**cfg, "token": "new"}
    monkeypatch.setattr(discover.dispatcharr, "list_channels", flaky_list)
    monkeypatch.setattr(discover.dispatcharr, "refresh_token", slow_refresh)

    async def one():
        with Session(engine) as own:        # each build has its own session
            return await discover._darr_channels(own, own.get(Source, src.id))

    a, b = await asyncio.gather(one(), one())
    assert len(a) == len(b) == 1            # both rows got their channels
    assert len(refreshes) == 1              # the loser re-read the winner's token


async def test_nowon_keeps_the_mix_when_dispatcharr_dies(db, track, monkeypatch):
    # the row's mix survives a Dispatcharr outage: the first good build
    # remembers the channel names (KV), and while Dispatcharr is down the
    # section paints from those names instead of dropping the whole source
    # and leaving the row to one plugin (what the owner saw: RTVE-only)
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    for cid in (5, 6):
        track(Airing(source_id=src.id, channel_id=cid, start=now - 60,
                     end=now + 600, title=f"Programa {cid}"))

    async def good_list(base, tok):
        return [{"id": 5, "name": "La 1", "number": 1, "logo_id": None},
                {"id": 6, "name": "La 2", "number": 2, "logo_id": None}]
    monkeypatch.setattr(discover.dispatcharr, "list_channels", good_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "plugin": "RTVE Play", "media": "tv"}])
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "channel": "La 1", "live": True,
                 "epg": {"now": {"titulo": "Telediario 1",
                                 "fin": "2026-12-14T22:00:00+01:00"}}}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)

    first = await discover.nowon_items(db, "es")
    kinds = [i["action"]["target"]["kind"] for i in first]
    assert "darr" in kinds and "plugin" in kinds

    # Dispatcharr dies (429 on the token endpoint, connection refused…): the
    # next build answers with the remembered names, the row keeps alternating
    async def dead_list(base, tok):
        raise httpx.ConnectError("Dispatcharr down")
    monkeypatch.setattr(discover.dispatcharr, "list_channels", dead_list)
    discover._mem.clear()
    second = await discover.nowon_items(db, "es")
    kinds = [i["action"]["target"]["kind"] for i in second]
    assert kinds[:2] == ["darr", "plugin"]
    assert sum(1 for k in kinds if k == "darr") == 2


async def test_nowon_without_names_and_without_history_drops_the_source(db, track, monkeypatch):
    # a brand-new source that has never answered and is down now: nothing to
    # paint for it (no names, no stale names) — the plugin alone carries the
    # section, and the log says why
    src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}",
                       config_json='{"url": "http://d:80", "token": "t"}'))
    now = time.time()
    track(Airing(source_id=src.id, channel_id=5, start=now - 60,
                 end=now + 600, title="Programa 5"))

    async def dead_list(base, tok):
        raise httpx.ConnectError("Dispatcharr down")
    monkeypatch.setattr(discover.dispatcharr, "list_channels", dead_list)
    monkeypatch.setattr(discover.registry, "browsable", lambda: [
        {"id": "tve_live", "plugin": "RTVE Play", "media": "tv"}])
    async def fake_browse(pid, q, limit, offset=0):
        return [{"ref": "live:la-1", "channel": "La 1", "live": True,
                 "epg": {"now": {"titulo": "Telediario 1",
                                 "fin": "2026-12-14T22:00:00+01:00"}}}]
    monkeypatch.setattr(discover.registry, "browse", fake_browse)
    monkeypatch.setattr(discover.teleonline, "now_next",
                        lambda db, name, ts=None: None)
    items = await discover.nowon_items(db, "es")
    assert [i["action"]["target"]["kind"] for i in items] == ["plugin"]


# ---- recent: the newest additions across every library ------------------------------

def _fake_plex_page(monkeypatch, items):
    async def fake(base, tok, cid, key, start=0, size=60,
                   sort="addedAt:desc", **kw):
        return {"total": len(items), "start": 0, "items": items}
    monkeypatch.setattr(discover.plex, "list_items", fake)


async def test_recent_merges_and_maps_targets(db, track, monkeypatch):
    now = time.time()
    plex_src = track(Source(kind="plex", name=f"dc-plex-{next(_c)}"))
    plex_lib = track(Library(source_id=plex_src.id, source_key="1",
                             title="Movies", kind="movie", added=True,
                             config_json=json.dumps({"base": "http://p:32400",
                                                     "access_token": "t"})))
    fs_src = track(Source(kind="local", name=f"dc-local-{next(_c)}"))
    fs_lib = track(Library(source_id=fs_src.id, source_key="p",
                           title="Pelis", kind="movie", added=True))
    darr_src = track(Source(kind="dispatcharr", name=f"dc-darr-{next(_c)}"))
    darr_lib = track(Library(source_id=darr_src.id, source_key="vod:movies",
                             title="Darr Pelis", kind="movie", added=True))
    _fake_plex_page(monkeypatch, [
        {"ratingKey": "10", "title": "Plex New", "year": 2026,
         "addedAt": now, "thumb": "/t/10.jpg", "kind": "movie"},
        {"ratingKey": "11", "title": "Plex Old", "year": 2020,
         "addedAt": now - 86400, "kind": "movie"}])

    def fake_fs(lib_id, start, size, sort, q, lang):
        return {"total": 1, "start": 0, "items": [
            {"ratingKey": "f1", "title": "FS New", "addedAt": now - 60,
             "thumb": "https://image.tmdb.org/x.jpg", "kind": "movie",
             "_fs": {"src": fs_src.id, "path": "peli.mkv"}}]}
    monkeypatch.setattr(discover.fslib, "items", fake_fs)

    async def fake_darr(db_, lib_, start, size, sort, q, lang):
        return {"total": 1, "start": 0, "items": [
            {"ratingKey": "77", "title": "VOD New", "year": "2025",
             "addedAt": int((now - 30) * 1000),   # VOD stores milliseconds
             "kind": "movie",
             "_darr": {"src": darr_src.id, "uuid": "u1", "ctype": "movie"}}]}
    monkeypatch.setattr(discover.darrvod, "items", fake_darr)

    items = await discover.recent_items(db, "es")
    assert [i["title"] for i in items] == ["Plex New", "VOD New", "FS New",
                                           "Plex Old"]
    assert items[0]["action"] == {"type": "play", "start": 0,
                                  "target": {"kind": "plex",
                                             "lib_id": plex_lib.id,
                                             "rating_key": "10"}}
    assert items[0]["subtitle"] == "2026"
    assert items[0]["poster_url"] == \
        f"/api/plex/image/{plex_lib.id}?path=%2Ft%2F10.jpg"
    assert items[1]["action"]["target"] == {"kind": "darrvod",
                                            "src_id": darr_src.id,
                                            "ctype": "movie", "uuid": "u1"}
    assert items[2]["action"]["target"] == {"kind": "file",
                                            "src_id": fs_src.id,
                                            "path": "peli.mkv"}
    assert items[2]["poster_url"] == "https://image.tmdb.org/x.jpg"
    # each card carries its real origin for the web's corner badge
    assert (items[0]["source"], items[0]["source_name"]) == ("plex", "Plex")
    assert (items[1]["source"], items[1]["source_name"]) == ("dispatcharr",
                                                             "Dispatcharr")
    assert (items[2]["source"], items[2]["source_name"]) == ("local", "Local")
    # every recent item says which full-screen page the web should open
    assert items[0]["detail"] == {"page": "movie", "lib": plex_lib.id,
                                  "key": "10"}
    assert items[1]["detail"] == {"page": "movie", "lib": darr_lib.id,
                                  "key": "77"}
    assert items[2]["detail"] == {"page": "movie", "lib": fs_lib.id,
                                  "key": "f1"}


async def test_recent_series_open_their_show_page(db, track, monkeypatch):
    # a show opens the series page; an episode opens its show (the
    # grandparent's key), never a bare episode card
    src = track(Source(kind="plex", name=f"dc-plex-{next(_c)}"))
    lib = track(Library(source_id=src.id, source_key="2", title="Shows",
                        kind="show", added=True,
                        config_json=json.dumps({"base": "http://p:32400",
                                                "access_token": "t"})))
    now = time.time()
    _fake_plex_page(monkeypatch, [
        {"ratingKey": "20", "title": "The Show", "type": "show",
         "addedAt": now},
        {"ratingKey": "21", "title": "One Episode", "type": "episode",
         "grandparentRatingKey": "20", "addedAt": now - 1}])
    items = await discover.recent_items(db, "es")
    assert {i["title"]: i["detail"] for i in items} == {
        "The Show": {"page": "series", "lib": lib.id, "key": "20"},
        "One Episode": {"page": "series", "lib": lib.id, "key": "20"}}


async def test_recent_caps_at_twenty(db, track, monkeypatch):
    src = track(Source(kind="plex", name=f"dc-plex-{next(_c)}"))
    track(Library(source_id=src.id, source_key="1", title="Movies",
                  kind="movie", added=True,
                  config_json=json.dumps({"base": "http://p:32400",
                                          "access_token": "t"})))
    now = time.time()
    _fake_plex_page(monkeypatch, [
        {"ratingKey": str(i), "title": f"Peli {i}", "addedAt": now - i}
        for i in range(25)])
    items = await discover.recent_items(db, "es")
    assert len(items) == 20
    assert items[0]["title"] == "Peli 0"


async def test_recent_dead_library_never_kills_the_section(db, track,
                                                           monkeypatch):
    now = time.time()
    dead = track(Source(kind="plex", name=f"dc-dead-{next(_c)}"))
    track(Library(source_id=dead.id, source_key="1", title="Dead",
                  kind="movie", added=True,
                  config_json=json.dumps({"base": "http://p:32400",
                                          "access_token": "t"})))
    alive = track(Source(kind="local", name=f"dc-alive-{next(_c)}"))
    track(Library(source_id=alive.id, source_key="p", title="Pelis",
                  kind="movie", added=True))

    async def boom(*a, **k):
        raise RuntimeError("plex down")
    monkeypatch.setattr(discover.plex, "list_items", boom)

    def fake_fs(lib_id, start, size, sort, q, lang):
        return {"total": 1, "start": 0, "items": [
            {"ratingKey": "f1", "title": "FS New", "addedAt": now,
             "_fs": {"src": alive.id, "path": "peli.mkv"}}]}
    monkeypatch.setattr(discover.fslib, "items", fake_fs)
    items = await discover.recent_items(db, "es")
    assert [i["title"] for i in items] == ["FS New"]


async def test_recent_slow_library_never_kills_the_section(db, track,
                                                           monkeypatch):
    # a hung Plex is paid for on its own clock: the libraries that answer
    # still paint the row
    now = time.time()
    slow = track(Source(kind="plex", name=f"dc-slow-{next(_c)}"))
    track(Library(source_id=slow.id, source_key="1", title="Slow",
                  kind="movie", added=True,
                  config_json=json.dumps({"base": "http://p:32400",
                                          "access_token": "t"})))
    alive = track(Source(kind="local", name=f"dc-alive-{next(_c)}"))
    track(Library(source_id=alive.id, source_key="p", title="Pelis",
                  kind="movie", added=True))

    async def hang(*a, **k):
        await asyncio.sleep(30)
    monkeypatch.setattr(discover.plex, "list_items", hang)

    def fake_fs(lib_id, start, size, sort, q, lang):
        return {"total": 1, "start": 0, "items": [
            {"ratingKey": "f1", "title": "FS New", "addedAt": now,
             "_fs": {"src": alive.id, "path": "peli.mkv"}}]}
    monkeypatch.setattr(discover.fslib, "items", fake_fs)
    monkeypatch.setattr(discover, "_BUDGET_RECENT_LIB", 0.2)
    items = await discover.recent_items(db, "es")
    assert [i["title"] for i in items] == ["FS New"]


async def test_mute_exception_names_itself_in_the_log(db, caplog):
    # a bare TimeoutError has an empty str(): the warning must still say what
    # killed the build — that silence is how nowon vanished unnoticed once
    async def boom(db_):
        raise TimeoutError()
    with caplog.at_level(logging.WARNING, logger="vass.discover"):
        items = await discover._cached("mute:test", 60.0, 5.0, boom, db)
    assert items == []
    assert "discover mute:test: TimeoutError()" in caplog.text


async def test_recent_absent_without_libraries(db, monkeypatch):
    monkeypatch.setattr(discover, "_libraries", lambda db: [])
    secs = await discover.sections(db, 1, f"t{next(_c)}")
    assert "recent" not in [s["id"] for s in secs]


# ---- trending: TMDB trends and premieres ---------------------------------------------

def _fake_tmdb(monkeypatch, calls=None):
    def fake(path, params, lang="en"):
        if calls is not None:
            calls.append((path, lang))
        if path == "/trending/movie/week":
            return {"results": [{"id": 1, "title": "Duna",
                                 "poster_path": "/d.jpg",
                                 "release_date": "2024-03-01"}]}
        if path == "/trending/tv/week":
            return {"results": [{"id": 2, "name": "La Casa",
                                 "poster_path": "/c.jpg",
                                 "first_air_date": "2023-06-01"}]}
        if path == "/movie/upcoming":
            return {"results": [{"id": 1, "title": "Duna",
                                 "release_date": "2024-03-01"},
                                {"id": 3, "title": "Por Estrenar",
                                 "release_date": "2026-01-01"}]}
        if path == "/tv/on_the_air":
            return {"results": [{"id": 2, "name": "La Casa",
                                 "first_air_date": "2023-06-01"}]}
        if path == "/tv/2":     # the season enrichment of «La Casa»
            return {"number_of_seasons": 2,
                    "last_episode_to_air": {"season_number": 2,
                                            "air_date": "2023-06-01"}}
        raise AssertionError(f"unexpected TMDB call: {path}")
    monkeypatch.setattr(metadata, "_tmdb", fake)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    return fake


async def test_trending_absent_without_key(db):
    # the default settings carry no TMDB key: the section simply doesn't exist
    assert await discover.trending_items(db, f"tt{next(_c)}") == []


async def test_trending_merges_dedupes_and_caches_on_disk(db, monkeypatch):
    lang = f"tt{next(_c)}"
    calls = []
    _fake_tmdb(monkeypatch, calls)
    items = await discover.trending_items(db, lang)
    # trends first, premieres after, the double Duna/La Casa deduped
    assert [i["title"] for i in items] == ["Duna", "La Casa", "Por Estrenar"]
    # the movie wears its TMDB date at full precision (the test lang is a
    # made-up code, so it rides the English pattern)
    assert items[0]["subtitle"] == "March 1, 2024"
    # the series says which season it's on (its detail says 2, aired 2023)
    assert items[1]["subtitle"] == "T2 · 2023"
    # a premiere TMDB only dated to the year (2026-01-01 disguise) says just 2026
    assert items[2]["subtitle"] == "2026"
    assert items[0]["action"] == {"type": "search", "query": "Duna"}
    assert items[0]["poster_url"].endswith("/w500/d.jpg")
    # the web home routes trends to the TMDB card with these (the picker
    # ignores them and keeps the search action above)
    assert (items[0]["tmdb_kind"], items[0]["tmdb_id"]) == ("movie", 1)
    assert (items[1]["tmdb_kind"], items[1]["tmdb_id"]) == ("tv", 2)
    assert all(c[1] == lang for c in calls), "TMDB answers in the user's language"
    n = len(calls)
    again = await discover.trending_items(db, lang)
    assert [i["title"] for i in again] == [i["title"] for i in items]
    assert len(calls) == n, "the disk cache must answer the second call"


async def test_trending_series_show_their_season(db, monkeypatch):
    # a 2006 show in the trends must not read like a premiere: the tv items
    # that have episodes aired carry «T5 · 2025» (last episode aired), and
    # one that TMDB won't answer for keeps its honest date instead of guessing
    # (2020-01-01 is TMDB's disguise for a bare year, so the date is just 2020)
    lang = f"tt{next(_c)}"

    def fake(path, params, lang="en"):
        if path in ("/trending/movie/week", "/movie/upcoming", "/tv/on_the_air"):
            return {"results": []}
        if path == "/trending/tv/week":
            return {"results": [
                {"id": 10, "name": "Veterana", "first_air_date": "2006-05-01"},
                {"id": 11, "name": "SinDetalle", "first_air_date": "2020-01-01"}]}
        if path == "/tv/10":
            return {"number_of_seasons": 5,
                    "last_episode_to_air": {"season_number": 5,
                                            "air_date": "2025-11-30"}}
        raise OSError("TMDB down for /tv/11")
    monkeypatch.setattr(metadata, "_tmdb", fake)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    items = await discover.trending_items(db, lang)
    assert items[0]["subtitle"] == "T5 · 2025"
    assert items[1]["subtitle"] == "2020"


async def test_trending_premieres_wear_their_date(db, monkeypatch):
    # a premiere the calendar hasn't reached: the date takes the label's
    # place at whatever precision TMDB has — full day and month in the
    # user's language, month only when the day doesn't arrive, and a series
    # that hasn't aired anything still shows its date (no season to tell)
    lang = f"tt{next(_c)}"

    def fake(path, params, lang="en"):
        if path == "/trending/movie/week":
            return {"results": [{"id": 20, "title": "Con fecha",
                                 "release_date": "2027-03-16"}]}
        if path == "/movie/upcoming":
            return {"results": [{"id": 21, "title": "Solo mes",
                                 "release_date": "2027-09"}]}
        if path in ("/trending/tv/week", "/tv/on_the_air"):
            return {"results": [{"id": 22, "name": "Sin emitir",
                                 "first_air_date": "2027-05-04"}]}
        if path == "/tv/22":     # nothing aired: there is no season to say
            return {"number_of_seasons": 0, "last_episode_to_air": None}
        raise AssertionError(f"unexpected TMDB call: {path}")
    monkeypatch.setattr(metadata, "_tmdb", fake)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    items = await discover.trending_items(db, lang)
    by = {i["title"]: i["subtitle"] for i in items}
    assert by["Con fecha"] == "March 16, 2027"
    assert by["Solo mes"] == "September 2027"
    assert by["Sin emitir"] == "May 4, 2027"
    # and in Spanish the same dates read the Spanish way
    es = await discover.trending_items(db, "es")
    by = {i["title"]: i["subtitle"] for i in es}
    assert by["Con fecha"] == "16 de marzo de 2027"
    assert by["Solo mes"] == "septiembre de 2027"
    assert by["Sin emitir"] == "4 de mayo de 2027"


async def test_trending_failure_serves_the_stale_cache(db, monkeypatch):
    lang = f"tt{next(_c)}"
    kv_put(db, f"{discover._TRENDING_KEY}:{lang}",
           json.dumps({"fresh": time.time() - 86400,
                       "data": [{"title": "De Ayer"}]}))

    def boom(path, params, lang="en"):
        raise OSError("TMDB unreachable")
    monkeypatch.setattr(metadata, "_tmdb", boom)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    items = await discover.trending_items(db, lang)
    assert [i["title"] for i in items] == ["De Ayer"]


async def test_trending_failure_without_cache_is_absent(db, monkeypatch):
    def boom(path, params, lang="en"):
        raise OSError("TMDB unreachable")
    monkeypatch.setattr(metadata, "_tmdb", boom)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    assert await discover.trending_items(db, f"tt{next(_c)}") == []


# ---- order, isolation and the caches ---------------------------------------------------

def _patch_builders(monkeypatch, cont=None, nowon=None, recent=None,
                    trending=None):
    async def c(d, u, l):
        return cont if cont is not None else []

    async def n(d, l):
        return nowon if nowon is not None else []

    async def r(d, l):
        return recent if recent is not None else []

    async def t(d, l, fresh=False):
        return trending if trending is not None else []
    monkeypatch.setattr(discover, "cont_items", c)
    monkeypatch.setattr(discover, "nowon_items", n)
    monkeypatch.setattr(discover, "recent_items", r)
    monkeypatch.setattr(discover, "trending_items", t)


async def test_order_and_failed_section_never_blocks(db, monkeypatch):
    async def c(d, u, l):
        return [{"title": "a"}]

    async def n(d, l):
        return [{"title": "b"}]

    async def dead(d, l):
        raise RuntimeError("dead library world")

    async def t(d, l, fresh=False):
        return [{"title": "d"}]
    monkeypatch.setattr(discover, "cont_items", c)
    monkeypatch.setattr(discover, "nowon_items", n)
    monkeypatch.setattr(discover, "recent_items", dead)
    monkeypatch.setattr(discover, "trending_items", t)
    secs = await discover.sections(db, 1, f"t{next(_c)}")
    assert [s["id"] for s in secs] == ["cont", "nowon", "trending"]
    assert secs[0]["title_key"] == "cont"
    assert secs[1]["title_key"] == "tvnow"
    assert secs[2]["title_key"] == "trending"


async def test_warm_cache_does_not_rebuild(db, monkeypatch):
    lang = f"t{next(_c)}"
    n = {"c": 0}

    async def counting(d, u, l):
        n["c"] += 1
        return [{"title": "a"}]
    monkeypatch.setattr(discover, "cont_items", counting)
    _patch_builders(monkeypatch)
    monkeypatch.setattr(discover, "cont_items", counting)
    await discover.sections(db, 5, lang)
    await discover.sections(db, 5, lang)
    assert n["c"] == 1, "the second call must be answered from the cache"


async def test_stale_served_while_refreshing(db, monkeypatch):
    lang = f"t{next(_c)}"
    discover._mem[f"cont:9:{lang}"] = (time.time() - 1, [{"title": "stale"}])
    _patch_builders(monkeypatch)

    async def slow(d, u, l):
        await asyncio.sleep(0.05)
        return [{"title": "fresh"}]
    monkeypatch.setattr(discover, "cont_items", slow)
    secs = await discover.sections(db, 9, lang)
    # the home never waits: the stale answer goes out and the refresh runs behind
    assert secs[0]["items"][0]["title"] == "stale"
    await asyncio.sleep(0.15)     # let the background refresh land
    assert discover._mem[f"cont:9:{lang}"][1][0]["title"] == "fresh"


async def test_fresh_rebuilds_inline_instead_of_serving_stale(db, monkeypatch):
    """`fresh=` is the hard page load: the stale snapshot is NOT an answer,
    the section is rebuilt synchronously (the owner: Plex's onDeck updates
    the moment a client stops playing, so the first load after a move must
    show the new position — no second request)."""
    lang = f"t{next(_c)}"
    discover._mem[f"cont:9:{lang}"] = (time.time() - 1, [{"title": "stale"}])
    discover._mem[f"nowon:{lang}"] = (time.time() - 1, [{"title": "stale-nowon"}])
    n = {"cont": 0}

    async def c(d, u, l):
        n["cont"] += 1
        return [{"title": "fresh"}]
    _patch_builders(monkeypatch)
    monkeypatch.setattr(discover, "cont_items", c)
    secs = await discover.sections(db, 9, lang, fresh={"cont"})
    by = {s["id"]: s["items"][0]["title"] for s in secs}
    assert by["cont"] == "fresh", "the fresh path must never serve the stale snapshot"
    assert n["cont"] == 1, "the rebuild is inline: the answer waits for it"
    assert discover._mem[f"cont:9:{lang}"][1][0]["title"] == "fresh"
    # and only the named section pays: nowon rides the cached path as always
    assert by["nowon"] == "stale-nowon"


async def test_fresh_timeout_answers_with_stale_and_heals_behind(db, monkeypatch):
    """A source that doesn't answer inside the fresh budget is not the page's
    problem: the answer carries what the cache had and the background
    finishes healing on the section's own budget."""
    lang = f"t{next(_c)}"
    discover._mem[f"cont:9:{lang}"] = (time.time() - 1, [{"title": "stale"}])
    monkeypatch.setattr(discover, "_FRESH_BUDGET", 0.05)

    async def slow(d, u, l):
        await asyncio.sleep(0.2)
        return [{"title": "fresh"}]
    _patch_builders(monkeypatch)
    monkeypatch.setattr(discover, "cont_items", slow)
    secs = await discover.sections(db, 9, lang, fresh={"cont"})
    assert secs[0]["items"][0]["title"] == "stale"
    await asyncio.sleep(0.3)      # the background rebuild lands
    assert discover._mem[f"cont:9:{lang}"][1][0]["title"] == "fresh"


async def test_fresh_cold_failure_is_absent_and_heals_behind(db, monkeypatch):
    """Cold (no snapshot at all) and the source fails: the section is simply
    absent for this load — nothing honest to show — and the background heals
    so the next request finds it."""
    lang = f"t{next(_c)}"
    n = {"c": 0}

    async def flaky(d, u, l):
        n["c"] += 1
        if n["c"] == 1:
            raise OSError("Plex unreachable")
        return [{"title": "back"}]
    _patch_builders(monkeypatch)
    monkeypatch.setattr(discover, "cont_items", flaky)
    secs = await discover.sections(db, 42, lang, fresh={"cont"})
    assert [s["id"] for s in secs] == []
    await asyncio.sleep(0.1)      # the background rebuild lands
    assert discover._mem[f"cont:42:{lang}"][1][0]["title"] == "back"


def test_parse_fresh():
    assert discover.parse_fresh("") == set()
    assert discover.parse_fresh("cont") == {"cont"}
    assert discover.parse_fresh(" cont , nowon ") == {"cont", "nowon"}
    assert discover.parse_fresh("cont,cont") == {"cont"}
    assert discover.parse_fresh("all") == {"cont", "plugins", "nowon", "recent",
                                           "trending"}
    # a typo must never turn a hard refresh into a cold build of everything
    assert discover.parse_fresh("cont,bogus") == {"cont"}


async def test_endpoint_fresh_param_rebuilds_inline(db, monkeypatch):
    lang = "es"
    discover._mem[f"cont:3:{lang}"] = (time.time() - 1, [{"title": "stale"}])
    _patch_builders(monkeypatch, cont=[{"title": "a"}])
    out = await discover_router.discover(lang=lang, fresh="cont",
                                         user=SimpleNamespace(id=3), db=db)
    assert out["sections"][0]["items"][0]["title"] == "a"
    # without the parameter the same stale snapshot still serves (SWR intact)
    discover._mem[f"cont:3:{lang}"] = (time.time() - 1, [{"title": "stale"}])
    out = await discover_router.discover(lang=lang,
                                         user=SimpleNamespace(id=3), db=db)
    assert out["sections"][0]["items"][0]["title"] == "stale"


async def test_endpoint_shape(db, monkeypatch):
    _patch_builders(monkeypatch, cont=[{"title": "a"}])
    out = await discover_router.discover(lang="es",
                                         user=SimpleNamespace(id=3), db=db)
    assert [s["id"] for s in out["sections"]] == ["cont"]
