"""El ajuste global `trailerAutoplay` (owner, 20-dic): la SPA lo lee en
GET /api/settings y lo guarda con PUT — el servidor solo porta la bandera
(off por defecto), quien la obedece es la ficha: con ON abre con el tráiler
ya sonando, en mudo (política de autoplay de los navegadores)."""
import itertools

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


def test_trailer_autoplay_off_by_default(db):
    u = _user(db)
    assert settings_router.get_settings(u, db)["trailerAutoplay"] is False


def test_trailer_autoplay_roundtrips(db):
    u = _user(db)
    r = settings_router.put_settings(settings_router.SettingsIn(trailerAutoplay=True), u, db)
    assert r["trailerAutoplay"] is True
    assert settings_router.get_settings(u, db)["trailerAutoplay"] is True
    # and it can go back off (the toggle is a toggle)
    r = settings_router.put_settings(settings_router.SettingsIn(trailerAutoplay=False), u, db)
    assert r["trailerAutoplay"] is False
    assert settings_router.get_settings(u, db)["trailerAutoplay"] is False


def test_trailer_autoplay_coerced_and_untouchable_others(db):
    u = _user(db)
    # saved with the type of its default: a truthy junk value becomes a bool,
    # and the settings that weren't sent stay exactly where they were
    r = settings_router.put_settings(settings_router.SettingsIn(trailerAutoplay=1), u, db)
    assert r["trailerAutoplay"] is True
    assert r["movieDetail"] == settings_mod.DEFAULTS["movieDetail"]
    assert r["pgsSubs"] == settings_mod.DEFAULTS["pgsSubs"]
