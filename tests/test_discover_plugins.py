"""The Discover «plugins» row: every hub provider lends its main apartado.

The contract (docs/plugins.md, the owner's Netflix ask of 27-dic): a fifth
section, `plugins`, between cont and nowon; each provider with hub sections
lends its `main` apartado (the first when nobody marks one), interleaved
round-robin so one showcase can't monopolise the row; items carry the plain
plugin play target (the picker) and the `detail` page "plugin" (the web opens
the plugin's own ficha). A provider that fails or crawls loses its seat this
build, not the row; live refs never ride (the shelf row is VOD)."""
import pytest
from sqlmodel import Session

from vass import discover
from vass.db import engine


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def _caches():
    discover._mem.clear()
    discover._refreshing.clear()
    yield
    discover._mem.clear()
    discover._refreshing.clear()


class FakeRegistry:
    """The hub surface plugins_items touches: section_sources, sections,
    section. Providers are {id: (sections, items)}; an Exception in either
    slot fails that call the way a dead plugin would."""

    def __init__(self, providers):
        self._p = providers
        self.section_calls = []

    def section_sources(self):
        return [{"id": pid, "title": pid, "plugin": f"Plugin {pid}",
                 "plugin_id": f"pl_{pid}"} for pid in self._p]

    async def sections(self, provider_id):
        secs, _ = self._p[provider_id]
        if isinstance(secs, Exception):
            raise secs
        return secs

    async def section(self, provider_id, sid, limit, offset=0):
        self.section_calls.append((provider_id, sid))
        _, items = self._p[provider_id]
        if isinstance(items, Exception):
            raise items
        return items[offset:offset + limit]


def _item(ref, title):
    return {"ref": ref, "title": title, "poster": f"http://x/{ref}.jpg"}


async def test_shelf_row_interleaves_the_main_apartados(db, monkeypatch):
    reg = FakeRegistry({
        "nfl": ([{"id": "destacados", "title": "Destacados", "main": True},
                 {"id": "otro", "title": "Otro"}],
                [_item(f"nf:{i}", f"peli {i}") for i in range(5)]),
        "yt": ([{"id": "sugeridos", "title": "Sugeridos"}],   # no main: first wins
               [_item(f"yt:{i}", f"vídeo {i}") for i in range(5)]),
    })
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_items(db, "es")
    # round-robin: the row alternates while both providers have rows
    assert [i["title"] for i in items] == \
        [f"{a} {i}" for i in range(5) for a in ("peli", "vídeo")]
    # the main apartado is the one asked for (yt has no main → its first)
    assert ("nfl", "destacados") in reg.section_calls
    assert ("yt", "sugeridos") in reg.section_calls
    # the item shape: play target for the picker, ficha page for the web
    nfl = items[0]
    assert nfl["action"] == {"type": "play", "start": 0,
                             "target": {"kind": "plugin", "provider": "nfl",
                                        "ref": "nf:0"}}
    assert nfl["detail"] == {"page": "plugin", "plugin": "pl_nfl",
                             "provider": "nfl", "ref": "nf:0"}
    assert nfl["source"] == "plugin" and nfl["source_name"] == "Plugin nfl"
    assert nfl["poster_url"] == "http://x/nf:0.jpg"
    assert nfl["subtitle"] == "Plugin nfl"


async def test_live_refs_stay_out(db, monkeypatch):
    reg = FakeRegistry({"tv": ([{"id": "canal", "title": "Canal"}],
                               [_item("live:1", "directo"),
                                _item("vod:2", "película")])})
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_items(db, "es")
    assert [i["title"] for i in items] == ["película"]


async def test_a_broken_provider_loses_its_seat_not_the_row(db, monkeypatch):
    reg = FakeRegistry({
        "dead": (RuntimeError("portal down"), None),
        "ok": ([{"id": "s", "title": "S"}], [_item("ok:1", "viva")]),
    })
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_items(db, "es")
    assert [i["title"] for i in items] == ["viva"]


async def test_row_is_capped(db, monkeypatch):
    monkeypatch.setattr(discover, "_PLUGINS_PER_SOURCE", 20)
    reg = FakeRegistry({f"p{n}": ([{"id": "s", "title": "S"}],
                                  [_item(f"r{n}:{i}", f"p{n} {i}")
                                   for i in range(20)])
                        for n in range(3)})
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_items(db, "es")
    assert len(items) == discover._PLUGINS_CAP


# ---- the showcase declaration and the dead-provider filter (owner, 27-dic) ----


async def test_showcase_false_keeps_the_shelf_out(db, monkeypatch):
    # «quiero que ahí aparezca lo que yo quiero»: the lending section may
    # say it isn't showcase material (va-yt's feed does, by default)
    reg = FakeRegistry({
        "yt": ([{"id": "feed", "title": "Feed", "main": True,
                 "showcase": False}], [_item("yt:1", "porquería")]),
        "nfl": ([{"id": "dest", "title": "Dest", "main": True}],
                [_item("nf:1", "película")]),
    })
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_items(db, "es")
    assert [i["title"] for i in items] == ["película"]
    assert ("yt", "feed") not in reg.section_calls


async def test_plugins_all_lends_deeper(db, monkeypatch):
    monkeypatch.setattr(discover, "_PLUGINS_ALL_PER_SOURCE", 3)
    reg = FakeRegistry({"nfl": ([{"id": "s", "title": "S"}],
                                [_item(f"n:{i}", f"p{i}") for i in range(10)])})
    monkeypatch.setattr(discover, "registry", reg)
    items = await discover.plugins_all(db, "es")
    assert len(items) == 3          # a page per provider, not a taste
    assert ("nfl", "s") in reg.section_calls


def test_dead_provider_items_are_the_dead_walk():
    it = {"action": {"type": "play",
                     "target": {"kind": "plugin", "provider": "yt", "ref": "x"}}}
    native = {"action": {"type": "play", "target": {"kind": "plex"}}}
    assert discover._provider_dead(it, {"nfl"})
    assert not discover._provider_dead(it, {"yt"})
    assert not discover._provider_dead(native, set())


async def test_sections_filter_the_dead_without_waiting_for_the_cache(
        db, monkeypatch):
    # the row was built while YouTube was alive; the switch says it isn't:
    # the answer must not carry its posters even though the cache still does
    reg = FakeRegistry({"yt": ([{"id": "s", "title": "S"}],
                               [_item("yt:1", "vídeo")])})
    reg.live_provider_ids = lambda: set(reg._p)
    monkeypatch.setattr(discover, "registry", reg)

    async def no_cont(_db, _uid, _lang): return []
    async def no_nowon(_db, _lang): return []
    async def no_recent(_db, _lang): return []
    async def no_trending(_db, _lang, fresh=False): return []
    monkeypatch.setattr(discover, "cont_items", no_cont)
    monkeypatch.setattr(discover, "nowon_items", no_nowon)
    monkeypatch.setattr(discover, "recent_items", no_recent)
    monkeypatch.setattr(discover, "trending_items", no_trending)

    secs = await discover.sections(db, 1, "es")
    assert [s["id"] for s in secs] == ["plugins"]
    reg._p = {}                     # the owner turns YouTube off
    # same request, warm cache, dead provider: the trace is simply gone
    assert await discover.sections(db, 1, "es") == []


def test_invalidate_clears_the_row_caches():
    discover._mem["plugins:es"] = (9e99, [{"title": "fantasma"}])
    discover.invalidate()
    assert discover._mem == {}
