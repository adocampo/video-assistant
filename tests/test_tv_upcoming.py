"""GET /api/tv/upcoming: «when do they show it again?» — future airings of a
program on any Dispatcharr channel, for the guide card's «Next on TV».

The airings are inserted straight into the table the refresh job fills (no
Dispatcharr in the tests, and `_chans` is faked for the channel names). The
match is on the normalized title, so the same strip written slightly
differently by another channel still counts; past airings, ones outside the
window, and disabled sources never appear."""
import time
from types import SimpleNamespace

import pytest
from sqlmodel import Session, delete

from vass import epg
from vass.db import Source, engine
from vass.epg import Airing
from vass.routers import sources


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def grid(db, monkeypatch):
    """Two Dispatcharr sources (one disabled) with a handful of airings
    around now; the channel names come from a fake `_chans`."""
    src = Source(kind="dispatcharr", name="test-darr", config_json="{}")
    off = Source(kind="dispatcharr", name="test-off", config_json="{}",
                 enabled=False)
    db.add(src)
    db.add(off)
    db.commit()
    now = time.time()

    def add(source, cid, title, s_off, e_off, sub="", desc=""):
        db.add(Airing(source_id=source.id, channel_id=cid, tvg_id="",
                      start=now + s_off, end=now + e_off,
                      title=title, sub_title=sub, description=desc))

    # the program asked about: one airing in an hour, one in two days
    add(src, 1, "La Película", 3600, 5400, sub="La reposición",
        desc="(Cine) Una película muy buena.")
    add(src, 2, "LA PELICULA!", 2 * 86400, 2 * 86400 + 5400)
    # same airing stored twice by the grid (the dedup case)
    add(src, 1, "La Película", 3600, 5400)
    # noise: already aired, out of the window, another title, off source
    add(src, 1, "La Película", -7200, -3600)
    add(src, 3, "La Película", 9 * 86400, 9 * 86400 + 3600)
    add(src, 4, "Otra Cosa", 3600, 5400)
    add(off, 1, "La Película", 3600, 5400)
    db.commit()

    async def fake_chans(db_, s):
        return {1: {"name": "La 1", "number": 1, "logo_id": 7},
                2: {"name": "Antena 3", "number": 3, "logo_id": 8}}
    monkeypatch.setattr(epg, "_chans", fake_chans)
    yield SimpleNamespace(src=src, off=off, now=now)

    db.exec(delete(Airing).where(
        Airing.source_id.in_([src.id, off.id])))  # type: ignore[attr-defined]
    db.delete(src)
    db.delete(off)
    db.commit()


async def test_upcoming_finds_future_repeats(db, grid):
    out = await epg.upcoming(db, "La Película")
    assert [x["channel"] for x in out] == ["La 1", "Antena 3"], \
        "future airings sorted by start, normalized title match, no dupes"
    first = out[0]
    assert first["src_id"] == grid.src.id
    assert first["channel_id"] == 1 and first["number"] == 1
    assert first["logo_id"] == 7
    assert first["sub_title"] == "La reposición"
    assert first["description"] == "Una película muy buena."
    assert first["start"].endswith("Z") and first["end"].endswith("Z")
    assert first["start"] < first["end"]


async def test_upcoming_window_and_limit(db, grid):
    assert len(await epg.upcoming(db, "La Película", days=1)) == 1
    assert len(await epg.upcoming(db, "La Película", limit=1)) == 1


async def test_upcoming_nothing_is_not_an_error(db, grid):
    assert await epg.upcoming(db, "Nada de esto") == []
    assert await epg.upcoming(db, "") == []


async def test_upcoming_endpoint_shape(db, grid):
    out = await sources.tv_upcoming(title="La Película", days=7, limit=24,
                                    user=None, db=db)
    assert [x["channel"] for x in out["items"]] == ["La 1", "Antena 3"]
    out = await sources.tv_upcoming(title="Nada de esto", days=7, limit=24,
                                    user=None, db=db)
    assert out == {"items": []}
