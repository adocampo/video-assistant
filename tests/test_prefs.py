"""/api/prefs — per-user preferences (today: the web player's subtitle style).

They live in KV under prefs:{user.id}: the style follows the user across
browsers and never leaks into the global settings (whoever shares the server
paints their own subtitles)."""
import itertools

import pytest
from pydantic import ValidationError
from sqlmodel import Session, delete

from vass.db import KV, User, engine
from vass.routers import settings as settings_router

_c = itertools.count()


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


def _user(db, tag):
    u = User(username=f"prefs-{tag}-{next(_c)}")
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _clean(db, u):
    db.exec(delete(KV).where(KV.key == f"prefs:{u.id}"))
    db.delete(u)
    db.commit()


def test_prefs_answer_the_defaults(db):
    u = _user(db, "def")
    assert settings_router.get_prefs(u, db) == {"subStyle": "default",
                                                "subColor": "white",
                                                "searchHistory": [],
                                                "personView": "list"}
    _clean(db, u)


def test_search_history_roundtrips_and_caps(db):
    # the palette's «recent searches» ride the same per-user prefs: they
    # follow the user across browsers, and the server keeps them sane
    u = _user(db, "hist")
    r = settings_router.put_prefs(
        settings_router.PrefsIn(searchHistory=["sonic", "", "  la casa ", "sonic"]),
        u, db)
    assert r["searchHistory"] == ["sonic", "la casa"]   # blanks and repeats out
    assert settings_router.get_prefs(u, db)["searchHistory"] == ["sonic", "la casa"]
    # a flood is capped (the palette shows half a dozen; nobody stores a novel)
    r = settings_router.put_prefs(
        settings_router.PrefsIn(searchHistory=[f"q{i}" for i in range(50)]), u, db)
    assert len(r["searchHistory"]) == 10
    # and it doesn't disturb the subtitle style sitting next to it
    assert r["subStyle"] == "default"
    _clean(db, u)


def test_prefs_put_merges_and_persists(db):
    u = _user(db, "put")
    r = settings_router.put_prefs(settings_router.PrefsIn(subStyle="box"), u, db)
    assert r == {"subStyle": "box", "subColor": "white", "searchHistory": [],
                 "personView": "list"}
    # the second call only touches the color: the style stays
    r = settings_router.put_prefs(settings_router.PrefsIn(subColor="yellow"), u, db)
    assert r == {"subStyle": "box", "subColor": "yellow", "searchHistory": [],
                 "personView": "list"}
    assert settings_router.get_prefs(u, db) == r
    _clean(db, u)


def test_prefs_are_per_user(db):
    a, b = _user(db, "a"), _user(db, "b")
    settings_router.put_prefs(settings_router.PrefsIn(subStyle="outline"), a, db)
    assert settings_router.get_prefs(a, db)["subStyle"] == "outline"
    assert settings_router.get_prefs(b, db)["subStyle"] == "default"
    _clean(db, a)
    _clean(db, b)


def test_person_view_roundtrips(db):
    # the filmography toggle of the person card: rows or grid, remembered
    # per user like everything else here
    u = _user(db, "pview")
    r = settings_router.put_prefs(settings_router.PrefsIn(personView="grid"), u, db)
    assert r["personView"] == "grid"
    assert settings_router.get_prefs(u, db)["personView"] == "grid"
    # and it doesn't disturb its neighbours
    assert r["subStyle"] == "default"
    _clean(db, u)


def test_prefs_reject_unknown_styles():
    # the style is painted through ::cue: only the three known ones exist
    with pytest.raises(ValidationError):
        settings_router.PrefsIn(subStyle="vhs-burn-in")
    with pytest.raises(ValidationError):
        settings_router.PrefsIn(subColor="chartreuse")
    # the person card knows exactly two looks
    with pytest.raises(ValidationError):
        settings_router.PrefsIn(personView="mosaic")
