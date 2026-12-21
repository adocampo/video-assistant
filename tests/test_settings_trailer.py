"""Los ajustes del hero (owner, 21-dic): interruptores independientes que
la SPA lee en GET /api/settings y guarda con PUT — `heroAuto` ("off",
"trailer", "theme": qué se autoreproduce al abrir la ficha), `heroTrailerSound`
y `heroThemeSound` (el tráiler / la sintonía arrancan con sonido cuando
intervienen por su cuenta) y `heroFallback` (si lo preferido no está, se
intenta EL OTRO con sus propios ajustes). El servidor solo porta los valores;
quien los obedece es la ficha.

El viejo `trailerAutoplay` sigue aceptándose en POST y sigue leyéndose de
blobs antiguos, migrado a los interruptores: off→off, trailer_muted→trailer
+ sonido off, trailer_sound→trailer + sonido on, theme→theme + sonido on;
el booleano aún más viejo: true→trailer_muted, false→off."""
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


def _hero(r):
    """the four hero switches of a settings answer, as one tuple"""
    return (r["heroAuto"], r["heroTrailerSound"], r["heroThemeSound"],
            r["heroFallback"])


def test_hero_switches_off_by_default(db):
    u = _user(db)
    assert _hero(settings_router.get_settings(u, db)) == \
        ("off", False, False, False)
    # the old key is gone from the answer: the SPA only sees the switches
    assert "trailerAutoplay" not in settings_router.get_settings(u, db)


def test_hero_switches_roundtrip(db):
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(heroAuto="theme", heroThemeSound=True,
                                   heroFallback=True), u, db)
    assert _hero(r) == ("theme", False, True, True)
    assert _hero(settings_router.get_settings(u, db)) == \
        ("theme", False, True, True)
    r = settings_router.put_settings(
        settings_router.SettingsIn(heroAuto="trailer", heroTrailerSound=True,
                                   heroThemeSound=False, heroFallback=False),
        u, db)
    assert _hero(r) == ("trailer", True, False, False)


def test_hero_junk_falls_to_default(db):
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(heroAuto="karaoke"), u, db)
    assert r["heroAuto"] == settings_mod.DEFAULTS["heroAuto"]
    # and the settings that weren't sent stay exactly where they were
    assert r["movieDetail"] == settings_mod.DEFAULTS["movieDetail"]
    assert r["pgsSubs"] == settings_mod.DEFAULTS["pgsSubs"]


def test_old_trailer_autoplay_post_migrates(db):
    # the four old modes still ride POSTs from old clients, translated
    for mode, want in [("off", ("off", False, False, False)),
                       ("trailer_muted", ("trailer", False, False, False)),
                       ("trailer_sound", ("trailer", True, False, False)),
                       ("theme", ("theme", False, True, False))]:
        r = settings_router.put_settings(
            settings_router.SettingsIn(trailerAutoplay=mode), u := _user(db), db)
        assert _hero(r) == want, mode
    # junk old value → the default
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay="karaoke"), _user(db), db)
    assert r["heroAuto"] == "off"


def test_old_trailer_autoplay_boolean_post_migrates(db):
    # the old boolean toggle: ON was the muted trailer, OFF nothing
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay=True), u, db)
    assert _hero(r) == ("trailer", False, False, False)
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay=False), u, db)
    assert _hero(r) == ("off", False, False, False)


def test_new_keys_win_over_old_value_in_same_post(db):
    # both shapes in one request: the switches are the specific word, the
    # migrated old value only fills what the request didn't say
    u = _user(db)
    r = settings_router.put_settings(
        settings_router.SettingsIn(trailerAutoplay="theme", heroAuto="trailer"),
        u, db)
    assert r["heroAuto"] == "trailer"
    assert r["heroThemeSound"] is True   # the old theme still speaks


def test_old_boolean_stored_is_read_as_switches(db):
    # a KV blob saved before the switches still carries the old key: reading
    # the settings migrates it on the fly, the API never answers the old shape
    u = _user(db)
    db.merge(KV(key=settings_mod.KEY,
                value=json.dumps({"trailerAutoplay": "trailer_sound"})))
    db.commit()
    r = settings_router.get_settings(u, db)
    assert _hero(r) == ("trailer", True, False, False)
    assert "trailerAutoplay" not in r
