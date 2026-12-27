"""GET /api/person/{id} and POST /api/person/resolve, with TMDB mocked.

The person card is the door the cast faces open: TMDB's person + combined
credits, every title of the filmography marked against the libraries (the
same «do I have it?» index the TMDB cards use, VOD catalog included) and,
for series you own, one state word: have / partial / waiting / canceled.
What can't be computed isn't painted. The resolve endpoint is the fallback
for cards without a TMDB match: it answers a person id only when TMDB is
unambiguous — a doubtful name stays a plain, unclickable face."""
import pytest
from fastapi import HTTPException
from sqlmodel import Session

from vass import darrvod, metadata
from vass.db import Library, Source, engine
from vass.routers import series


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s
    # the marked person card caches its answer (the owner's anti-delay):
    # a test's marks must not leak into the next one's question
    from sqlmodel import delete
    from vass.db import KV
    with Session(engine) as s:
        s.exec(delete(KV).where(KV.key.like("person:marked:%")))
        s.commit()


@pytest.fixture()
def tmdb(monkeypatch):
    """Fake TMDB with one person, a handful of titles and two homonym
    actors; every call is recorded."""
    calls: list[tuple] = []

    def route(path: str, params: dict, lang: str) -> dict:
        if path == "/person/6161":
            return {"name": "Glen Powell", "birthday": "1988-11-21",
                    "birthplace": "Austin, Texas, USA", "deathday": None,
                    "biography": ("" if not lang.startswith("es") else
                                  "Nacido en Austin, actor texano."),
                    "profile_path": "/gp.jpg", "imdb_id": "nm1570529",
                    "also_known_as": ["Glenn Thomas Powell Jr."]}
        if path == "/person/6161/combined_credits":
            return {"cast": [
                {"id": 361740, "media_type": "movie", "title": "Top Gun",
                 "release_date": "2022-05-24", "poster_path": "/tg.jpg",
                 "character": "Lt. Bradley Bradshaw", "popularity": 40.0},
                {"id": 47663, "media_type": "tv", "name": "The Ark",
                 "first_air_date": "2023-04-04", "poster_path": "/ark.jpg",
                 "character": "Lt. James Brice", "popularity": 30.0},
                {"id": 111, "media_type": "tv", "name": "Half Show",
                 "first_air_date": "2019-01-01", "poster_path": "/hs.jpg",
                 "character": "Guy", "popularity": 20.0},
                {"id": 222, "media_type": "tv", "name": "Done Show",
                 "first_air_date": "2010-01-01", "poster_path": "/ds.jpg",
                 "character": "Dude", "popularity": 15.0},
                {"id": 333, "media_type": "tv", "name": "Dead Show",
                 "first_air_date": "2015-01-01", "poster_path": "/dd.jpg",
                 "character": "Ghost", "popularity": 10.0},
                {"id": 444, "media_type": "movie", "title": "Vod Movie",
                 "release_date": "2021-01-01", "poster_path": "/vm.jpg",
                 "character": "Copy", "popularity": 9.0},
                {"id": 555, "media_type": "tv", "name": "Old Serial",
                 "first_air_date": "2001-01-01", "poster_path": "/os.jpg",
                 "character": "A / B / C", "popularity": 8.0},
                # a second credit in a title already listed: must not repeat
                {"id": 361740, "media_type": "movie", "title": "Top Gun",
                 "release_date": "2022-05-24", "poster_path": "",
                 "character": "", "popularity": 40.0},
                {"id": 666, "media_type": "movie", "title": "Not Mine",
                 "release_date": "2024-01-01", "poster_path": "/nm.jpg",
                 "character": "Nobody", "popularity": 5.0},
                {"id": 777, "media_type": "tv", "name": "Not Mine Either",
                 "first_air_date": "2024-01-01", "poster_path": "/nme.jpg",
                 "character": "None", "popularity": 4.0},
                {"id": 888, "media_type": "tv", "name": "Zero Pop",
                 "first_air_date": "2020-01-01", "poster_path": "/zp.jpg",
                 "character": "", "popularity": 0.0},
                # the most popular credit of them all — but TMDB has no date
                # for it: popularity is data now, the calendar orders
                {"id": 999, "media_type": "movie", "title": "No Date",
                 "poster_path": "/nd.jpg", "character": "Extra",
                 "popularity": 99.0},
            ]}
        if path == "/search/person":
            q = (params.get("query") or "").strip().lower()
            if q == "glen powell":
                return {"results": [
                    {"id": 6161, "name": "Glen Powell",
                     "popularity": 40.0, "known_for_department": "Acting",
                     "known_for": [{"title": "Top Gun", "media_type": "movie"}]},
                ]}
            if q == "chris evans":
                # two homonyms too close to call without a hint
                return {"results": [
                    {"id": 166, "name": "Chris Evans", "popularity": 50.0,
                     "known_for": [{"title": "Captain America"}]},
                    {"id": 700603, "name": "Chris Evans", "popularity": 12.0,
                     "known_for": [{"title": "The Ark"}]},
                ]}
            if q == "johnny nobody":
                return {"results": [
                    {"id": 999999, "name": "Johnny Nobody",
                     "popularity": 0.2, "known_for": []},
                ]}
            if q == "glen howell":
                # TMDB fuzzy-matches a lookalike: not the exact name, so the
                # best guess is not good enough to point a face anywhere
                return {"results": [
                    {"id": 6161, "name": "Glenn Powell", "popularity": 40.0,
                     "known_for": []},
                ]}
            return {"results": []}
        if path == "/tv/47663":
            return {"name": "The Ark", "first_air_date": "2023-04-04",
                    "status": "Returning Series", "number_of_seasons": 2,
                    "credits": {"cast": [
                        {"id": 22397, "name": "Christie Burke",
                         "character": "Sharon Garnet", "profile_path": "/cb.jpg"},
                        {"id": 1111, "name": "Glen Powell",
                         "character": "Rook", "profile_path": "/gp.jpg"}]}}
        if path == "/tv/111":
            return {"name": "Half Show", "status": "Returning Series",
                    "number_of_seasons": 3, "credits": {"cast": []}}
        if path == "/tv/222":
            return {"name": "Done Show", "status": "Ended",
                    "number_of_seasons": 2, "credits": {"cast": []}}
        if path == "/tv/333":
            return {"name": "Dead Show", "status": "Canceled",
                    "number_of_seasons": 2, "credits": {"cast": []}}
        if path == "/movie/361740":
            return {"title": "Top Gun", "release_date": "2022-05-24",
                    "credits": {"cast": [
                        {"id": 6161, "name": "Glen Powell",
                         "character": "Hangman", "profile_path": "/gp.jpg"}]}}
        raise AssertionError(f"unexpected TMDB call: {path}")

    def fake(path: str, params: dict, lang: str = "en") -> dict:
        calls.append((path, dict(params), lang))
        return route(path, params, lang)

    monkeypatch.setattr(metadata, "_tmdb", fake)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    return calls


# ---- the card: shape, language, cache ---------------------------------------

async def test_person_card_shape_and_order(tmdb, db, monkeypatch):
    monkeypatch.setattr(series, "_inlibrary_added", lambda db, want, all_: {})
    monkeypatch.setattr(darrvod, "inlib_index", lambda db: {})
    out = await series.person_card(6161, lang="en", user=None, db=db)
    assert out["name"] == "Glen Powell"
    assert out["birthday"] == "1988-11-21"
    assert out["birthplace"] == "Austin, Texas, USA"
    assert out["profile"].endswith("w500/gp.jpg")
    # filmography: chronological — year desc, the undated ones last (the
    # most popular credit of all rides at the end precisely because popularity
    # is data now, not the order), one entry per title (the repeated Top Gun
    # credit didn't duplicate it), role «A / B / C» trimmed to two
    films = out["filmography"]
    assert [f["tmdb_id"] for f in films] == \
        [666, 777, 47663, 361740, 444, 888, 111, 333, 222, 555, 999]
    assert films[-1]["tmdb_id"] == 999 and films[-1]["year"] is None
    # inside 2024 the more popular rides first (the tie-break is popularity)
    assert [f["popularity"] for f in films[:2]] == [5.0, 4.0]
    top = next(f for f in films if f["tmdb_id"] == 361740)
    assert top == {"kind": "movie", "tmdb_id": 361740, "title": "Top Gun",
                   "year": "2022", "role": "Lt. Bradley Bradshaw",
                   "poster": metadata.TMDB_IMG + "/w342/tg.jpg",
                   "popularity": 40.0,
                   "in_library": False, "source": None,
                   "library_id": None, "rating_key": None, "state": None}
    assert next(f for f in films if f["tmdb_id"] == 555)["role"] == "A / B"
    # nothing owned: no marks invented
    assert all(not f["in_library"] and f["state"] is None for f in films)


async def test_person_card_bio_in_the_users_language(tmdb, db, monkeypatch):
    monkeypatch.setattr(series, "_inlibrary_added", lambda db, want, all_: {})
    monkeypatch.setattr(darrvod, "inlib_index", lambda db: {})
    out = await series.person_card(6161, lang="es", user=None, db=db)
    assert out["bio"] == "Nacido en Austin, actor texano."
    # the ask rides the chain (Spanish with English behind it)
    assert any(str(c[2]).startswith("es") for c in tmdb)
    # and it's cached per language: the English visit is a different card
    out = await series.person_card(6161, lang="en", user=None, db=db)
    assert out["bio"] == ""


async def test_person_card_cached(tmdb, db, monkeypatch):
    monkeypatch.setattr(series, "_inlibrary_added", lambda db, want, all_: {})
    monkeypatch.setattr(darrvod, "inlib_index", lambda db: {})
    await series.person_card(6161, lang="en", user=None, db=db)
    n = len(tmdb)
    out = await series.person_card(6161, lang="en", user=None, db=db)
    assert out["name"] == "Glen Powell"
    assert len(tmdb) == n, "the second call must not touch TMDB"


async def test_person_card_unknown_person_is_404(monkeypatch, db):
    def notfound(path, params, lang="en"):
        raise metadata.urllib.error.HTTPError(path, 404, "Not Found", None, None)
    monkeypatch.setattr(metadata, "_tmdb", notfound)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: True)
    with pytest.raises(HTTPException) as e:
        await series.person_card(1, lang="en", user=None, db=db)
    assert e.value.status_code == 404


# ---- the marks: the four states against the libraries ------------------------

def _own_index():
    """What the «do I have it?» index answers for the fixture filmography:
    the Plex movie, the complete airing series (2 of 2), the half series
    (1 of 3), the ended complete one (2 of 2) and the canceled one."""
    return {"movie:361740": {"library_id": 2, "ratingKey": "500",
                             "title": "Top Gun", "year": 2022},
            "tv:47663": {"library_id": 3, "ratingKey": "30705",
                         "title": "The Ark", "year": 2023, "seasons": 2},
            "tv:111": {"library_id": 3, "ratingKey": "300",
                       "title": "Half Show", "year": 2019, "seasons": 1},
            "tv:222": {"library_id": 4, "ratingKey": "fQWRr",
                       "title": "Done Show", "year": None, "seasons": 2},
            "tv:333": {"library_id": 3, "ratingKey": "333",
                       "title": "Dead Show", "year": 2015, "seasons": 1}}


async def _marked(db, monkeypatch):
    monkeypatch.setattr(series, "_inlibrary_added", lambda db, want, all_: _own_index())
    monkeypatch.setattr(darrvod, "inlib_index",
                        lambda db: {"444": {"library_id": 5, "rating_key": "91",
                                            "title": "Vod Movie", "year": "2021"}})
    out = await series.person_card(6161, lang="en", user=None, db=db)
    return {f["tmdb_id"]: f for f in out["filmography"]}


async def test_mark_green_with_source_badge(tmdb, db, monkeypatch):
    films = await _marked(db, monkeypatch)
    top = films[361740]
    assert (top["in_library"], top["source"], top["state"]) == (True, "plex", "have")
    assert top["rating_key"] == "500"
    # an ended series you own whole is the usual green (the library row isn't
    # a real one here: the badge falls to plex, the honest default)
    assert (films[222]["source"], films[222]["state"]) == ("plex", "have")
    # the VOD copy is in the library too, wearing its own badge
    vm = films[444]
    assert (vm["in_library"], vm["source"], vm["state"]) == (True, "vod", "have")
    assert vm["rating_key"] == "91"


async def test_mark_partial_waiting_canceled(tmdb, db, monkeypatch):
    films = await _marked(db, monkeypatch)
    assert films[111]["state"] == "partial"      # 1 of 3 seasons
    assert films[47663]["state"] == "waiting"    # 2 of 2, still airing
    assert films[333]["state"] == "canceled"     # canceled: red, owned or not
    # what the libraries don't have stays unmarked
    assert films[666]["state"] is None and not films[666]["in_library"]


def test_own_state_the_four_words_and_the_honest_green(tmdb, db):
    # the words _mark_filmography paints, straight from TMDB's card
    assert series._own_state(db, 111, 1) == "partial"     # airing, 1 of 3
    assert series._own_state(db, 47663, 2) == "waiting"   # airing, whole
    assert series._own_state(db, 222, 2) == "have"        # ended, whole
    assert series._own_state(db, 333, 2) == "canceled"    # canceled
    assert series._own_state(db, 333, 0) == "canceled"    # canceled, half
    # not computable: no local count, or no TMDB card → the honest green
    assert series._own_state(db, 47663, None) == "have"
    assert series._own_state(db, 99999, 2) == "have"


def test_source_of_the_three_badges(db):
    src_local = Source(kind="local", name="NAS test")
    db.add(src_local)
    db.commit()
    lib = Library(source_id=src_local.id, source_key="/movies",
                  title="Test files", kind="movie", added=True)
    db.add(lib)
    db.commit()
    assert series._source_of(db, lib.id) == "local"
    assert series._source_of(db, None) == "plex"
    db.delete(lib)
    db.delete(src_local)
    db.commit()


# ---- the fallback: names → person, only when TMDB is sure --------------------

def test_resolve_clear_candidate(tmdb, db):
    got = metadata.person_resolve(db, "Glen Powell")
    assert got and got["id"] == 6161


def test_resolve_ambiguous_homonyms_are_nothing(tmdb, db):
    # 50 vs 12 popularity: not the five-fold gap a guess would need
    assert metadata.person_resolve(db, "Chris Evans") is None


def test_resolve_hint_picks_the_one_from_the_title(tmdb, db):
    # the same two homonyms, but the hint says whose cast we're resolving
    got = metadata.person_resolve(db, "Chris Evans", hint="The Ark")
    assert got and got["id"] == 700603


def test_resolve_inexact_names_are_ignored(tmdb, db):
    # TMDB answers «Glenn Powell» to «glen howell»: an inexact name is not
    # a match — a face must never open the wrong actor on a fuzzy guess
    assert metadata.person_resolve(db, "glen howell") is None


def test_resolve_single_exact_wins_alone(tmdb, db):
    got = metadata.person_resolve(db, "Johnny Nobody")
    assert got and got["id"] == 999999


def test_resolve_cached(tmdb, db):
    metadata.person_resolve(db, "Glen Powell")
    n = len(tmdb)
    metadata.person_resolve(db, "Glen Powell")
    assert len(tmdb) == n, "the second ask must not touch TMDB"


async def test_resolve_endpoint_batch(tmdb, db):
    out = await series.person_resolve_ep(
        series.PersonResolveIn(names=["Glen Powell", "Chris Evans",
                                       "Glen Powell", "", "Nobody Here"]),
        user=None, db=db)
    assert out == {"Glen Powell": 6161, "Chris Evans": None,
                   "Nobody Here": None}


# ---- the cast carries the person id (the match's credits) --------------------

def test_tmdb_cards_cast_carries_person_id(tmdb, db):
    det = metadata.tv_details(db, 47663, "en")
    assert det["cast"][0] == {"name": "Christie Burke", "role": "Sharon Garnet",
                              "thumb": metadata.TMDB_IMG + "/w185/cb.jpg",
                              "tmdb_person_id": 22397}
