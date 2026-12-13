"""GET /api/tv/match: an EPG program title → TMDB card, with TMDB mocked.

The matcher is source-agnostic (Dispatcharr and plugin EPGs feed it the same
way): title + optional year + optional air date. It must answer matched:false
— never an error — when TMDB doesn't recognize the program, has no key, or
falls over; and it must cache (positives and negatives) for 24 h."""
import json

import pytest
from sqlmodel import Session

from vass import epg, metadata
from vass.db import engine
from vass.routers import sources


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def tmdb(monkeypatch):
    """Fake TMDB with a tiny catalog; every call is recorded."""
    calls: list[tuple] = []

    def route(path: str, params: dict) -> dict:
        if path == "/search/movie":
            q = (params.get("query") or "").lower()
            if "gladiator" in q:
                return {"results": [{"id": 98, "title": "Gladiator",
                                     "original_title": "Gladiator",
                                     "release_date": "2000-05-05",
                                     "poster_path": "/g.jpg",
                                     "vote_count": 14000, "popularity": 30.0}]}
            if "cinema paradiso" in q:
                return {"results": [{"id": 1171, "title": "Cinema Paradiso",
                                     "original_title": "Nuovo Cinema Paradiso",
                                     "release_date": "1988-11-17",
                                     "poster_path": "/c.jpg",
                                     "vote_count": 3000, "popularity": 12.0}]}
            return {"results": []}
        if path == "/movie/98":
            return {"title": "Gladiator", "release_date": "2000-05-05",
                    "genres": [{"name": "Action"}],
                    "overview": "A betrayed general.", "vote_average": 8.2,
                    "poster_path": "/g.jpg", "backdrop_path": "/gb.jpg",
                    "credits": {"cast": []}}
        if path == "/movie/1171":
            return {"title": "Cinema Paradiso", "release_date": "1988-11-17",
                    "genres": [{"name": "Drama"}],
                    "overview": "A projectionist and a boy.", "vote_average": 8.5,
                    "poster_path": "/c.jpg", "backdrop_path": "/cb.jpg",
                    "credits": {"cast": []}}
        if path == "/search/tv":
            q = (params.get("query") or "").lower()
            if q == "mythbusters":
                return {"results": [{"id": 2363, "name": "MythBusters",
                                     "original_name": "MythBusters",
                                     "first_air_date": "2003-01-23",
                                     "poster_path": "/m.jpg",
                                     "vote_count": 900, "popularity": 20.0}]}
            if q == "the bridge":
                return {"results": [{"id": 1431, "name": "The Bridge",
                                     "original_name": "Bron",
                                     "first_air_date": "2011-09-22",
                                     "poster_path": "/b.jpg",
                                     "vote_count": 300, "popularity": 10.0}]}
            return {"results": []}
        if path == "/tv/2363":
            return {"name": "MythBusters", "first_air_date": "2003-01-23",
                    "genres": [{"name": "Documentary"}],
                    "overview": "Myth, busted.", "vote_average": 7.9,
                    "poster_path": "/m.jpg", "backdrop_path": "/mb.jpg",
                    "credits": {"cast": []},
                    "seasons": [{"season_number": 1, "air_date": "2003-01-23"},
                                {"season_number": 3, "air_date": "2004-09-07"}]}
        if path == "/tv/2363/season/3/episode/5":
            return {"name": "Buried Alive / Brain Squeeze",
                    "overview": "Two myths tested.", "still_path": "/e35.jpg",
                    "air_date": "2004-10-11"}
        if path == "/tv/1431":
            return {"name": "The Bridge", "first_air_date": "2011-09-22",
                    "genres": [{"name": "Crime"}],
                    "overview": "A body on the bridge.", "vote_average": 8.4,
                    "poster_path": "/b.jpg", "backdrop_path": "/bb.jpg",
                    "credits": {"cast": []},
                    "seasons": [{"season_number": 1, "air_date": "2011-09-22"}]}
        if path == "/tv/1431/season/1":
            return {"name": "Season 1", "episodes": [
                {"episode_number": 1, "name": "Pilot",
                 "air_date": "2011-09-22", "overview": "Two bodies.",
                 "still_path": "/b1.jpg"},
                {"episode_number": 2, "name": "The Hunt",
                 "air_date": "2011-09-29", "overview": "", "still_path": ""},
            ]}
        raise AssertionError(f"unexpected TMDB call: {path}")

    def fake(path: str, params: dict, lang: str = "en") -> dict:
        calls.append((path, dict(params), lang))
        return route(path, params)

    monkeypatch.setattr(metadata, "_tmdb", fake)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    return calls


# ---- the pure helpers -----------------------------------------------------

def test_ep_hint_parses_the_usual_spellings():
    assert epg._ep_hint("MythBusters T3/E5") == (3, 5, "MythBusters")
    assert epg._ep_hint("MythBusters T3 · E5") == (3, 5, "MythBusters")
    assert epg._ep_hint("MythBusters S02E05") == (2, 5, "MythBusters")
    assert epg._ep_hint("MythBusters T3 Episodio 5") == (3, 5, "MythBusters")
    assert epg._ep_hint("Teletienda") == (None, None, "Teletienda")
    # a T/S glued to a letter isn't an episode marker
    assert epg._ep_hint("La Tentación T2") == (None, None, "La Tentación T2")


def test_date_str_normalizes():
    assert epg._date_str("2026-12-13T21:30:00Z") == "2026-12-13"
    assert epg._date_str("2026-12-13") == "2026-12-13"
    assert epg._date_str("not a date") == ""
    assert epg._date_str("") == ""


# ---- matching -------------------------------------------------------------

async def test_match_movie(tmdb, db):
    out = await epg.match_program(db, "Gladiator", year="2000")
    assert out["matched"] is True
    assert out["type"] == "movie"
    assert out["tmdb_id"] == 98
    assert out["rating"] == 8.2 and out["votes"] == 14000
    assert out["poster"].endswith("w500/g.jpg")
    assert out["backdrop"].endswith("w1280/gb.jpg")
    assert out["synopsis"] == "A betrayed general."
    assert out["genres"] == ["Action"]
    assert out["episode"] is None


async def test_match_movie_year_inside_title(tmdb, db):
    # no year param: «(2000)» inside the EPG title is enough
    out = await epg.match_program(db, "Gladiator (2000)")
    assert out["matched"] is True and out["tmdb_id"] == 98


async def test_match_tv_episode_from_title_hint(tmdb, db):
    out = await epg.match_program(db, "MythBusters T3/E5")
    assert out["matched"] is True
    assert out["type"] == "tv"
    assert out["tmdb_id"] == 2363
    ep = out["episode"]
    assert ep["season"] == 3 and ep["episode"] == 5
    assert ep["title"] == "Buried Alive / Brain Squeeze"
    assert ep["still"].endswith("w780/e35.jpg")
    assert ep["synopsis"] == "Two myths tested."


async def test_match_tv_episode_from_date(tmdb, db):
    # no hint in the title: the EPG date pins the episode by air_date
    out = await epg.match_program(db, "The Bridge",
                                  date="2011-09-22T21:00:00Z")
    assert out["matched"] is True and out["tmdb_id"] == 1431
    ep = out["episode"]
    assert ep["season"] == 1 and ep["episode"] == 1
    assert ep["title"] == "Pilot"


async def test_match_tv_date_without_episode(tmdb, db):
    # a date no episode aired on: the show card comes out without episode
    out = await epg.match_program(db, "The Bridge",
                                  date="2015-01-01T21:00:00Z")
    assert out["matched"] is True and out["tmdb_id"] == 1431
    assert out["episode"] is None


async def test_match_unknown_program_is_not_an_error(tmdb, db):
    out = await epg.match_program(db, "Teletienda de madrugada")
    assert out == {"matched": False}


async def test_match_without_key_is_not_an_error(monkeypatch, db):
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: False)
    assert await epg.match_program(db, "Gladiator") == {"matched": False}


async def test_match_tmdb_down_is_not_an_error(monkeypatch, db):
    def boom(path, params, lang="en"):
        raise OSError("TMDB unreachable")
    monkeypatch.setattr(metadata, "_tmdb", boom)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    assert await epg.match_program(db, "Gladiator Down") == {"matched": False}


# ---- cache ----------------------------------------------------------------

async def test_match_cached_24h(tmdb, db):
    first = await epg.match_program(db, "Cinema Paradiso", year="1988")
    n = len(tmdb)
    assert first["matched"] is True and n > 0
    second = await epg.match_program(db, "Cinema Paradiso", year="1988")
    assert second == first
    assert len(tmdb) == n, "the second call must not touch TMDB"
    # the negative is cached too: unknown titles don't hammer TMDB either
    await epg.match_program(db, "Teletienda Cacheada")
    n = len(tmdb)
    await epg.match_program(db, "Teletienda Cacheada")
    assert len(tmdb) == n


async def test_match_error_not_cached(monkeypatch, db):
    calls = {"n": 0}

    def boom(path, params, lang="en"):
        calls["n"] += 1
        raise OSError("TMDB unreachable")
    monkeypatch.setattr(metadata, "_tmdb", boom)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    await epg.match_program(db, "Gladiator Retry")
    assert calls["n"] > 0
    await epg.match_program(db, "Gladiator Retry")
    assert calls["n"] > 1, "a TMDB failure must not be cached"


# ---- the endpoint ----------------------------------------------------------

async def test_endpoint_shape(tmdb, db):
    out = await sources.tv_match(title="Gladiator", year="2000", date="",
                                 lang="en", user=None, db=db)
    assert out["matched"] is True and out["type"] == "movie"
    out = await sources.tv_match(title="Teletienda Endpoint", year="",
                                 date="", lang="en", user=None, db=db)
    assert out == {"matched": False}
