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
