"""El ajuste global `trailerAutoplay` (owner, 20-dic): cuatro modos para el
hero de las fichas — "off", "trailer_muted", "trailer_sound", "theme" — que
la SPA lee en GET /api/settings y guarda con PUT. El servidor solo porta el
valor; quien lo obedece es la ficha. Retrocompatible con el booleano viejo
que viajaba por la misma clave: true → "trailer_muted" (el ON de antes),
false → "off"."""
import itertools
import json

import pytest
from sqlmodel import Session

from vass import settings as settings_mod
from vass.db import KV, User, engine
from vass.routers import settings as settings_router

_c = itertools.count()


@pytest.fixture()
def db():
    with Session(engine) as s:
        before = s.get(KV, settings_mod.KEY)
        saved = before.value if before else None
        yield s
        # los settings son globales: se dejan como estaban para el resto de la suite
        r = s.get(KV, settings_mod.KEY)
        if saved is None:
            if r:
                s.delete(r)
        elif r:
            r.value = saved
        s.commit()
        settings_mod.load(s)


def _user(db):
    u = User(username=f"settr-{next(_c)}")
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def test_trailer_mode_off_by_default(db):
    u = _user(db)
    assert settings_router.get_settings(u, db)["trailerAutoplay"] == "off"


def test_trailer_mode_roundtrips(db):
    u = _user(db)
    for mode in settings_mod.TRAILER_MODES:
        r = settings_router.put_settings(
            settings_router.SettingsIn(trailerAutoplay=mode), u, db)
        assert r["trailerAutoplay"] == mode
        assert settings_router.get_settings(u, db)["trailerAutoplay"] == mode


def test_trailer_mode_boolean_is_backward_compatible(db):
    # the old toggle rides the same key: ON was the muted trailer, OFF nothing
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay=True), u, db)
    assert r["trailerAutoplay"] == "trailer_muted"
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay=False), u, db)
    assert r["trailerAutoplay"] == "off"


def test_trailer_mode_junk_falls_to_default(db):
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay="karaoke"), u, db)
    assert r["trailerAutoplay"] == settings_mod.DEFAULTS["trailerAutoplay"]
    # and the settings that weren't sent stay exactly where they were
    assert r["movieDetail"] == settings_mod.DEFAULTS["movieDetail"]
    assert r["pgsSubs"] == settings_mod.DEFAULTS["pgsSubs"]


def test_trailer_mode_old_boolean_stored_is_read_as_mode(db):
    # a KV blob saved before the four modes still carries a boolean: reading
    # the settings migrates it on the fly, the API never answers the old shape
    u = _user(db)
    db.merge(KV(key=settings_mod.KEY,
                value=json.dumps({"trailerAutoplay": True})))
    db.commit()
    assert settings_router.get_settings(u, db)["trailerAutoplay"] == "trailer_muted"
