"""The search's TMDB fan-out: the «you don't have it» group and its dedupe.

The dedupe rule (owner, 2026-12-15): match on the year EXACTLY and on the
ORIGINAL title when there is one — translated titles never match painted
titles. «Sonic 3: La película» (Plex, Spanish) is «Sonic the Hedgehog 3»
at TMDB: the two painted strings share nothing, but the originals do. And
file libraries carry release junk («Sonic the Hedgehog 3 [MULTI-SUB]»):
brackets come off before comparing. Everything else stays: when in doubt,
show — a duplicate hurts less than hiding something you don't have."""
import pytest

from vass import metadata as meta
from vass.routers import plex as plex_router


def _tmdb_movie(title, original, year, tmdb_id=1):
    return {"group": "tmdb", "kind": "movie", "tmdb_id": tmdb_id,
            "title": title, "original_title": original,
            "year": year, "poster": ""}


def _tmdb_tv(name, original, year, tmdb_id=2):
    return {"group": "tmdb", "kind": "tv", "tmdb_id": tmdb_id,
            "title": name, "original_title": original,
            "year": year, "poster": ""}


# --- dedupe: the Sonic case the owner named ------------------------------

def test_sonic_translated_dedupes_via_original():
    local = [{"kind": "movie", "title": "Sonic 3: La película",
              "originalTitle": "Sonic the Hedgehog 3", "year": 2024}]
    tmdb = [_tmdb_movie("Sonic 3: La película", "Sonic the Hedgehog 3", "2024")]
    assert meta.dedupe_tmdb(tmdb, local) == []


def test_sonic_junk_title_dedupes_after_brackets():
    # a file library's Plex title with the release tag: brackets come off,
    # the TMDB original matches what remains
    local = [{"kind": "movie", "title": "Sonic the Hedgehog 3 [MULTI-SUB]",
              "year": "2024"}]
    tmdb = [_tmdb_movie("Sonic the Hedgehog 3", "Sonic the Hedgehog 3", "2024")]
    assert meta.dedupe_tmdb(tmdb, local) == []


def test_translated_titles_match_directly():
    # when Plex stores the localized title and TMDB answers in the same
    # language, the painted titles match without needing the original
    local = [{"kind": "movie", "title": "Sonic 3: La película", "year": "2024"}]
    tmdb = [_tmdb_movie("Sonic 3: La película", "Sonic the Hedgehog 3", "2024")]
    assert meta.dedupe_tmdb(tmdb, local) == []


def test_series_dedupe_show_against_tv():
    local = [{"kind": "show", "title": "La Casa del Dragón",
              "originalTitle": "House of the Dragon", "year": "2022"}]
    tmdb = [_tmdb_tv("La Casa del Dragón", "House of the Dragon", "2022")]
    assert meta.dedupe_tmdb(tmdb, local) == []


def test_accents_and_case_are_ignored():
    local = [{"kind": "show", "title": "la casa del dragon", "year": "2022"}]
    tmdb = [_tmdb_tv("La Casa del Dragón", "House of the Dragon", "2022")]
    assert meta.dedupe_tmdb(tmdb, local) == []


# --- dedupe: conservative means the doubtful ones STAY --------------------

def test_different_year_is_not_a_match():
    # «Kick-Ass» (2010) is not «Kick-Ass 3» (2024) even with the same title
    local = [{"kind": "movie", "title": "Kick-Ass", "year": "2010"}]
    tmdb = [_tmdb_movie("Kick-Ass 3", "Kick-Ass 3", "2024")]
    assert len(meta.dedupe_tmdb(tmdb, local)) == 1


def test_missing_year_keeps_the_card():
    # no year on the local side: can't be sure → show it
    local = [{"kind": "movie", "title": "Dune", "year": None}]
    tmdb = [_tmdb_movie("Dune", "Dune", "2021")]
    assert len(meta.dedupe_tmdb(tmdb, local)) == 1


def test_different_kind_is_not_a_match():
    # a movie you own doesn't hide the series of the same name
    local = [{"kind": "movie", "title": "Fargo", "year": "1996"}]
    tmdb = [_tmdb_tv("Fargo", "Fargo", "2014")]
    assert len(meta.dedupe_tmdb(tmdb, local)) == 1


def test_airings_never_dedupe_tmdb():
    # a program in the guide is not proof you own the movie
    local = [{"kind": "airing", "title": "Sonic the Hedgehog 3", "start": "x"}]
    tmdb = [_tmdb_movie("Sonic the Hedgehog 3", "Sonic the Hedgehog 3", "2024")]
    assert len(meta.dedupe_tmdb(tmdb, local)) == 1


def test_episode_counts_as_the_series():
    local = [{"kind": "episode", "title": "The Green Girl",
              "grandparentTitle": "House of the Dragon", "year": "2022"}]
    tmdb = [_tmdb_tv("La Casa del Dragón", "House of the Dragon", "2022")]
    assert meta.dedupe_tmdb(tmdb, local) == []


def test_mixed_group_keeps_only_what_is_missing():
    local = [{"kind": "movie", "title": "Sonic 3: La película",
              "originalTitle": "Sonic the Hedgehog 3", "year": "2024"}]
    tmdb = [_tmdb_movie("Sonic 3: La película", "Sonic the Hedgehog 3", "2024", 1),
            _tmdb_movie("Mufasa: El Rey León", "Mufasa: The Lion King", "2024", 2)]
    out = meta.dedupe_tmdb(tmdb, local)
    assert [t["tmdb_id"] for t in out] == [2]


# --- search_group: the compact shape --------------------------------------

def test_search_group_shape(monkeypatch):
    def fake_tmdb(path, params, lang="en"):
        assert path == "/search/multi"     # one call carries both kinds
        return {"results": [
            {"media_type": "movie", "id": 10, "title": "Sonic 3: La película",
             "original_title": "Sonic the Hedgehog 3",
             "release_date": "2024-12-20", "poster_path": "/a.jpg"},
            {"media_type": "person", "id": 99, "name": "Jim Carrey"},
            {"media_type": "tv", "id": 20, "name": "Loki",
             "original_name": "Loki",
             "first_air_date": "2021-06-09", "poster_path": None},
        ]}
    monkeypatch.setattr(meta, "_tmdb", fake_tmdb)
    out = meta.search_group("sonic", "es")
    assert out[0] == {"group": "tmdb", "kind": "movie", "tmdb_id": 10,
                      "title": "Sonic 3: La película",
                      "original_title": "Sonic the Hedgehog 3",
                      "year": "2024",
                      "poster": "https://image.tmdb.org/t/p/w185/a.jpg"}
    assert out[1]["kind"] == "tv" and out[1]["year"] == "2021"
    assert out[1]["poster"] == ""
    assert len(out) == 2                    # persons are not media


# --- the endpoint: fan-out wired in ---------------------------------------

class _NoLibs:
    """db.exec(...) answers no library: the local group stays empty and the
    test only watches the TMDB fan-out."""
    def exec(self, *a, **k):
        class R:
            def all(self):
                return []
        return R()


@pytest.fixture()
def user():
    from vass.db import User
    return User(id=0, username="t")


async def test_search_answers_tmdb_group(user, monkeypatch):
    async def fake_epg(db, q, limit=100):
        return []
    monkeypatch.setattr(plex_router.epg, "search", fake_epg)
    monkeypatch.setattr(meta, "tmdb_configured", lambda: True)
    monkeypatch.setattr(meta, "search_group",
                        lambda q, lang="es": [_tmdb_movie("Nueva", "Nueva", "2025", 7)])
    r = await plex_router.global_search("nueva", "es", user, _NoLibs())
    assert r["items"] == []
    assert [t["tmdb_id"] for t in r["tmdb"]] == [7]


async def test_search_empty_query_skips_tmdb(user, monkeypatch):
    async def fake_epg(db, q, limit=100):
        return []
    called = []
    monkeypatch.setattr(plex_router.epg, "search", fake_epg)
    monkeypatch.setattr(meta, "tmdb_configured", lambda: True)
    monkeypatch.setattr(meta, "search_group",
                        lambda q, lang="es": called.append(q) or [])
    r = await plex_router.global_search("   ", "es", user, _NoLibs())
    assert r["tmdb"] == [] and called == []


async def test_search_without_tmdb_key_has_no_group(user, monkeypatch):
    async def fake_epg(db, q, limit=100):
        return []
    monkeypatch.setattr(plex_router.epg, "search", fake_epg)
    monkeypatch.setattr(meta, "tmdb_configured", lambda: False)
    r = await plex_router.global_search("sonic", "es", user, _NoLibs())
    assert r["tmdb"] == []


async def test_search_survives_a_dead_tmdb(user, monkeypatch):
    async def fake_epg(db, q, limit=100):
        return []
    def boom(q, lang="es"):
        raise OSError("TMDB not answering")
    monkeypatch.setattr(plex_router.epg, "search", fake_epg)
    monkeypatch.setattr(meta, "tmdb_configured", lambda: True)
    monkeypatch.setattr(meta, "search_group", boom)
    r = await plex_router.global_search("sonic", "es", user, _NoLibs())
    assert r["tmdb"] == []      # local results answer; the group is simply absent
