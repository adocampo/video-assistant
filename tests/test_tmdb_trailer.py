"""El tráiler de la ficha TMDB: la selección (pureza testeable) y el endpoint
con caché. Quien lo reproduce es un plugin que declara `ref_prefixes` — aquí
solo importa que la respuesta sea contenido, no marca."""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import metadata as M
from vass.auth import require_user
from vass.db import init_db
from vass.routers import series as SR


def vid(key, type_="Trailer", official=False, site="YouTube", name=None):
    return {"key": key, "type": type_, "official": official, "site": site,
            "name": name or f"{type_} {key}"}


# ---- la selección -----------------------------------------------------------

def test_pick_trailer_prefers_official_trailer():
    vids = [vid("t1", official=False), vid("te", "Teaser", True),
            vid("ot", official=True)]
    assert M.pick_trailer(vids) == {"yt": "ot", "name": "Trailer ot"}


def test_pick_trailer_falls_back_in_order():
    assert M.pick_trailer([vid("t1"), vid("ot", official=True)])["yt"] == "ot"
    # sin Trailer: el Teaser oficial; sin oficial: cualquier Teaser
    assert M.pick_trailer([vid("te", "Teaser"), vid("teo", "Teaser", True)])["yt"] == "teo"
    assert M.pick_trailer([vid("te", "Teaser"), vid("clip", "Clip")])["yt"] == "te"
    # y si no hay ni teaser, lo que YouTube trajera
    assert M.pick_trailer([vid("clip", "Clip"), vid("x", "Featurette")])["yt"] == "clip"


def test_pick_trailer_youtube_only_and_empty_safe():
    assert M.pick_trailer([vid("v", site="Vimeo")]) == {}
    assert M.pick_trailer([]) == {}
    assert M.pick_trailer(None) == {}
    assert M.pick_trailer([{"sin": "forma"}, None]) == {}


# ---- el endpoint -------------------------------------------------------------

@pytest.fixture()
def client(monkeypatch):
    init_db()
    calls = []

    def fake_tmdb(path, params, lang="en"):
        calls.append(path)
        return {"results": [vid("abc123", official=True, name="Tráiler oficial")]}

    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    monkeypatch.setattr(M, "_tmdb", fake_tmdb)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app), calls


def test_trailer_endpoint_movie_and_tv(client):
    c, calls = client
    r = c.get("/api/tmdb/movie/550/trailer")
    assert r.status_code == 200
    assert r.json() == {"yt": "abc123", "name": "Tráiler oficial"}
    assert calls == ["/movie/550/videos"]
    r = c.get("/api/tmdb/tv/1403/trailer")
    assert r.json()["yt"] == "abc123"
    assert calls[-1] == "/tv/1403/videos"


def test_trailer_endpoint_cached(client):
    c, calls = client
    c.get("/api/tmdb/movie/551/trailer")
    c.get("/api/tmdb/movie/551/trailer")
    assert len(calls) == 1          # la segunda visita no paga TMDB


def test_trailer_endpoint_empty_answer_is_also_cached(client, monkeypatch):
    # un "no tiene" también se cachea: la ficha no interroga TMDB en cada visita
    c, _ = client
    hits = []
    monkeypatch.setattr(M, "_tmdb",
                        lambda *a, **k: (hits.append(1) or {"results": []}))
    assert c.get("/api/tmdb/movie/777/trailer").json() == {}
    assert c.get("/api/tmdb/movie/777/trailer").json() == {}
    assert len(hits) == 1


def test_trailer_cache_expires(monkeypatch):
    # un tráiler se publica después del anuncio: el día se respeta, no es eterno
    from sqlmodel import Session
    from vass.db import engine, KV
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    calls = []
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: (
        calls.append(1) or {"results": [vid("nuevo")]}))
    with Session(engine) as db:
        assert M.tmdb_trailer(db, "movie", 999) == {"yt": "nuevo", "name": "Trailer nuevo"}
        assert M.tmdb_trailer(db, "movie", 999)["yt"] == "nuevo"
        assert len(calls) == 1
        # envejecemos la marca: la siguiente visita vuelve a TMDB
        r = db.get(KV, "tmdb:trailer:movie:999")
        import json
        r.value = json.dumps({"yt": "viejo", "name": "x",
                              "ts": time.time() - M._TRAILER_TTL - 1})
        db.commit()
        assert M.tmdb_trailer(db, "movie", 999)["yt"] == "nuevo"
        assert len(calls) == 2


def test_trailer_endpoint_bad_kind(client):
    c, _ = client
    assert c.get("/api/tmdb/people/550/trailer").status_code == 400
