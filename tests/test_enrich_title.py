"""Title+year enrichment: the core dresses cards whose source ships no ids.

The owner's live case (19-dic): va-pluto's detail() carries no imdb/tmdb id,
so its fichas went out without backdrop, with generic avatars for the cast
and zero related titles. The rule now: every card without external ids is
resolved against TMDB by title + year — the same similarity rules the Ctrl+K
palette dedupes with (normalized resemblance + a year that agrees or sits
one step away) — and from that match the card gets backdrop, cast photos and
related titles, exactly like a Plex card. The plugin never has to know.

The negative is cached too: what TMDB doesn't know isn't hammered on every
visit, and a TMDB that falls doesn't poison the cache with its error."""
import pytest
from sqlmodel import Session

from vass import metadata as meta
from vass.db import engine
from vass.routers import series


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def tmdb(monkeypatch):
    """A small TMDB: Nosferatu lives in 1979 and 2024 (the homonym the year
    must tell apart), one series, and recommendations for each. Every call
    is recorded so the cache tests can count them."""
    calls: list[tuple] = []

    def route(path: str, params: dict, lang: str) -> dict:
        calls.append((path, params.get("query"), params.get("year")))
        if path == "/search/movie":
            q = (params.get("query") or "").lower()
            if "nosferatu" in q:
                year = params.get("year")
                hits = [
                    {"id": 9029, "title": "Nosferatu",
                     "original_title": "Nosferatu: Phantom der Nacht",
                     "release_date": "1979-01-01", "poster_path": "/n79.jpg",
                     "popularity": 20.0},
                    {"id": 74137, "title": "Nosferatu",
                     "original_title": "Nosferatu",
                     "release_date": "2024-12-31", "poster_path": "/n24.jpg",
                     "popularity": 90.0},
                ]
                if year:
                    hits = [h for h in hits
                            if h["release_date"].startswith(str(year))]
                return {"results": hits}
            return {"results": []}
        if path == "/search/tv":
            q = (params.get("query") or "").lower()
            if "shark" in q:
                return {"results": [
                    {"id": 501, "name": "Shark Week",
                     "original_name": "Shark Week",
                     "first_air_date": "2020-07-01", "poster_path": "/sw.jpg",
                     "popularity": 10.0}]}
            if "marple" in q and " es" not in q:
                # the Pluto case: the catalog title wears a locale tail
                # («Miss Marple ES») that TMDB doesn't know — the search only
                # answers once the tail is off
                return {"results": [
                    {"id": 503, "name": "Agatha Christie: Miss Marple",
                     "original_name": "Agatha Christie's Marple",
                     "first_air_date": "2004-12-12", "poster_path": "/mm.jpg",
                     "popularity": 15.0}]}
            if "promesa" in q:
                # the flat-card case (La Promesa at RTVE): TMDB knows the
                # seasons the house will cut the flat episode list with
                return {"results": [
                    {"id": 505, "name": "La promesa",
                     "original_name": "La promesa",
                     "first_air_date": "2023-01-12", "poster_path": "/lp.jpg",
                     "popularity": 12.0}]}
            return {"results": []}
        if path == "/movie/9029":
            return {"id": 9029, "title": "Nosferatu the Vampyre",
                    "original_title": "Nosferatu: Phantom der Nacht",
                    "release_date": "1979-01-01", "genres": [{"name": "Horror"}],
                    "overview": "Count Orlok.", "vote_average": 7.6,
                    "vote_count": 900, "status": "Released",
                    "imdb_id": "tt0079501", "runtime": 107,
                    "backdrop_path": "/bd79.jpg", "poster_path": "/p79.jpg",
                    "credits": {"cast": [
                        {"id": 1, "name": "Klaus Kinski",
                         "character": "Dracula", "profile_path": "/kk.jpg"}]}}
        if path == "/movie/9029/recommendations":
            return {"results": [
                {"id": 400, "title": "Nosferatu (1922)",
                 "release_date": "1922-01-01", "poster_path": "/r.jpg",
                 "vote_average": 8.0}]}
        if path == "/tv/501":
            return {"id": 501, "name": "Shark Week",
                    "first_air_date": "2020-07-01", "genres": [],
                    "overview": "Sharks.", "vote_average": 6.0,
                    "vote_count": 10, "status": "Returning Series",
                    "imdb_id": "tt1111111", "number_of_seasons": 2,
                    "number_of_episodes": 10,
                    "backdrop_path": "/swbd.jpg", "poster_path": "/swp.jpg",
                    "credits": {"cast": []}, "created_by": [],
                    "origin_country": ["US"], "seasons": []}
        if path == "/tv/501/recommendations":
            return {"results": [
                {"id": 502, "name": "Jaws Docs", "first_air_date": "2019-01-01",
                 "poster_path": "/jd.jpg", "vote_average": 5.0}]}
        if path == "/tv/503":
            return {"id": 503, "name": "Agatha Christie: Miss Marple",
                    "original_name": "Agatha Christie's Marple",
                    "first_air_date": "2004-12-12", "genres": [],
                    "overview": "Marple.", "vote_average": 7.5,
                    "vote_count": 300, "status": "Ended",
                    "imdb_id": "tt0370104", "number_of_seasons": 6,
                    "number_of_episodes": 27,
                    "backdrop_path": "/mmbd.jpg", "poster_path": "/mmp.jpg",
                    "credits": {"cast": []}, "created_by": [],
                    "origin_country": ["GB"], "seasons": []}
        if path == "/tv/503/recommendations":
            return {"results": [
                {"id": 504, "name": "Poirot", "first_air_date": "1989-01-01",
                 "poster_path": "/po.jpg", "vote_average": 8.0}]}
        if path == "/tv/505":
            return {"id": 505, "name": "La promesa",
                    "first_air_date": "2023-01-12", "genres": [],
                    "overview": "Una venganza.", "vote_average": 8.6,
                    "vote_count": 152, "status": "Returning Series",
                    "imdb_id": "tt22325164", "number_of_seasons": 2,
                    "number_of_episodes": 372,
                    "backdrop_path": "/lpbd.jpg", "poster_path": "/lpp.jpg",
                    "credits": {"cast": []}, "created_by": [],
                    "origin_country": ["ES"],
                    "seasons": [
                        {"season_number": 0, "name": "Especiales",
                         "episode_count": 5, "poster_path": None,
                         "air_date": "2022-04-01"},
                        {"season_number": 1, "name": "T1", "episode_count": 122,
                         "poster_path": "/lp1.jpg", "air_date": "2023-01-12"},
                        {"season_number": 2, "name": "T2", "episode_count": 250,
                         "poster_path": "/lp2.jpg", "air_date": "2023-11-30"}]}
        if path == "/tv/505/recommendations":
            return {"results": []}
        if path.startswith("/find/"):
            return {"movie_results": [{"id": 9029}], "tv_results": []}
        return {"results": []}

    monkeypatch.setattr(meta, "_tmdb", route)
    monkeypatch.setattr(meta, "tmdb_configured", lambda: True)
    # the theme probe rides the enrichment now (theme_song): the suite stays
    # offline — the iTunes answers themselves are tested in test_theme_song
    monkeypatch.setattr(meta, "_itunes", lambda params: {"results": []})
    return calls


# --- resolve_title: the palette's rules, pointed at a card -------------------

def test_title_year_resolves_the_pluto_case(db, tmdb):
    # «Nosferatu» with the 1979 year must land on the 1979 film, not on the
    # more popular 2024 homonym: the year is the tiebreaker, as in the dedupe
    hit = meta.resolve_title(db, "Nosferatu", "1979", "movie", "es")
    assert hit == {"tmdb_id": 9029, "kind": "movie"}


def test_wrong_year_is_not_convincing(db, tmdb):
    # a card titled «Nosferatu» from 1999: neither homonym sits within a
    # step of the year → no match, no wrong dressing
    assert meta.resolve_title(db, "Nosferatu", "1999", "movie", "es") is None


def test_unrelated_title_never_matches(db, tmdb):
    assert meta.resolve_title(db, "Wobbly Vlog 9000", "2025", "movie", "es") is None


def test_negative_is_cached(db, tmdb):
    meta.resolve_title(db, "Wobbly Vlog 9000", "2025", "movie", "es")
    n = len(tmdb)
    assert meta.resolve_title(db, "Wobbly Vlog 9000", "2025", "movie", "es") is None
    assert len(tmdb) == n          # the second visit never knocked on TMDB


def test_positive_is_cached(db, tmdb):
    first = meta.resolve_title(db, "Nosferatu", "1979", "kind-missing", "es")
    n = len(tmdb)
    assert meta.resolve_title(db, "Nosferatu", "1979", "kind-missing", "es") == first
    assert len(tmdb) == n


def test_kind_tv_uses_the_tv_side(db, tmdb):
    hit = meta.resolve_title(db, "Shark Week", "2020", "tv", "es")
    assert hit == {"tmdb_id": 501, "kind": "tv"}


def test_locale_tail_comes_off_when_the_raw_title_finds_nothing(db, tmdb):
    # Pluto names its shows «… ES»: TMDB doesn't know the tail, and the
    # search only answers once the house tries the title without it
    assert meta.resolve_title(db, "Agatha Christie: Miss Marple ES",
                              "", "tv", "es") == {"tmdb_id": 503, "kind": "tv"}


# --- enrich: the card the SPA asks for, dressed from the match ----------------

def test_enrich_by_title_brings_backdrop_photos_and_recs(db, tmdb):
    e = meta.enrich(db, title="Nosferatu", year="1979", kind="movie", lang="es")
    assert e["tmdb_id"] == 9029 and e["kind"] == "movie"
    assert e["backdrop"].endswith("w1280/bd79.jpg")     # the hero's backdrop
    assert e["cast"][0]["thumb"].endswith("w185/kk.jpg")  # cast WITH photos
    assert e["recommendations"][0]["tmdb_id"] == 400      # «similares»


def test_enrich_by_title_guesses_kind_from_the_match(db, tmdb):
    # no kind declared: the match says what it is (tv here)
    e = meta.enrich(db, title="Shark Week", year="2020", lang="es")
    assert e["kind"] == "tv"
    assert e["recommendations"][0]["tmdb_id"] == 502


def test_enrich_prefers_imdb_over_title(db, tmdb):
    # with an imdb id the title never enters the game: /find answers
    e = meta.enrich(db, imdb="tt0079501", title="Totally Other Thing",
                    year="1979", kind="movie", lang="es")
    assert e["tmdb_id"] == 9029
    assert not any(p == "/search/movie" for p, _, _ in tmdb)


def test_enrich_without_any_handle_is_none(db, tmdb):
    assert meta.enrich(db, lang="es") is None


def test_enrich_endpoint_passes_title_and_year(db, tmdb, monkeypatch):
    # the route is thin: title + year ride straight into metadata.enrich
    seen = {}
    monkeypatch.setattr(meta, "enrich",
                        lambda d, **kw: (seen.update(kw), {"tmdb_id": 1})[1])
    out = series.tmdb_enrich(imdb="", tmdb=0, kind="movie", lang="es",
                             title="Nosferatu", year="1979",
                             user=None, db=db)
    assert out == {"tmdb_id": 1}
    assert seen["title"] == "Nosferatu" and str(seen["year"]) == "1979"


def test_enrich_tv_carries_the_season_plan(db, tmdb):
    # the flat-card case (La Promesa at RTVE: 977 episodes, no markers):
    # the house cuts the seasons following this plan — specials stay out,
    # the counts and posters ride with it
    e = meta.enrich(db, title="La promesa", year="2023", kind="tv", lang="es")
    assert e["tmdb_id"] == 505 and e["kind"] == "tv"
    assert [(s["season"], s["episode_count"]) for s in e["seasons"]] == \
        [(1, 122), (2, 250)]
    assert e["seasons"][0]["poster"].endswith("w300/lp1.jpg")
