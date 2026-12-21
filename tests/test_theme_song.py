"""La sintonía del hero (owner, 20-dic): la búsqueda vive en el core y viaja
con el enriquecimiento (theme_song {url, title, artist}).

Nota de realidad, sondeada EN VIVO antes de cablear: la iTunes Search API
pública RECHAZA media/entity=tvThemeSong y movieThemeSong (pertenecían a la
retirada Search Partner API, caída). El probe de la casa es la búsqueda de
música con el título, y solo se acepta cuando el nombre del tema ES el
título y el lanzamiento lleva señal de banda sonora — preciso antes que
ávido: la «La promesa» de Melendi no es la sintonía de La Promesa. Caché KV
del positivo Y del negativo; un iTunes caído no envenena (el error no se
guarda)."""
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from vass import metadata as M
from vass.auth import require_user
from vass.db import KV, engine, init_db
from vass.routers import series as SR


def track(name, collection="", artist="Various", year="", preview=True):
    return {"trackName": name, "collectionName": collection,
            "artistName": artist, "releaseDate": f"{year}-05-01" if year else "",
            "previewUrl": f"https://audio.example/{abs(hash(name)) % 999}.m4a"
            if preview else ""}


# ---- la selección (pureza testeable) -----------------------------------------

def test_pick_accepts_soundtrack_signal():
    # la forma real de Stranger Things: el tema se llama como la serie y el
    # álbum grita banda sonora
    res = [track("La promesa", "Melendi", "Melendi", "2014"),      # homónima sin señal
           track("Stranger Things",
                 "Stranger Things, Vol. 1 (A Netflix Original Series Soundtrack)",
                 "Kyle Dixon & Michael Stein", "2016")]
    out = M.pick_theme_song("Stranger Things", res, "2016")
    assert out["artist"] == "Kyle Dixon & Michael Stein"
    assert out["url"].startswith("https://audio.example/")
    assert out["title"] == "Stranger Things"


def test_pick_rejects_homonym_without_signal():
    # «La promesa» de Melendi tiene el título exacto y cero pinta de sintonía
    res = [track("La promesa", "Melendi", "Melendi", "2014")]
    assert M.pick_theme_song("La Promesa", res, "2022") == {}


def test_pick_rejects_title_mismatch_and_no_preview():
    assert M.pick_theme_song(
        "La Promesa", [track("El himno de La Promesa", "Banda Sonora")]) == {}
    assert M.pick_theme_song(
        "La Promesa", [track("La Promesa", "La Promesa (Banda Sonora)",
                             preview=False)]) == {}


def test_pick_year_prefers_never_vetoes():
    # la partitura oficial salió dos años después: el año prefiere, no veta
    res = [track("Dark", "Dark (Soundtrack from the Netflix Series)",
                 "Benjamin Wallfisch", "2017"),
           track("Dark", "Dark — Season 2 (Original Score)",
                 "Benjamin Wallfisch", "2019")]
    assert M.pick_theme_song("Dark", res, "2019")["artist"] == "Benjamin Wallfisch"
    # sin año en la ficha, gana la más reciente
    assert M.pick_theme_song("Dark", res)["title"] == "Dark"
    assert M.pick_theme_song("", res) == {}
    assert M.pick_theme_song("Dark", []) == {}


# ---- las pistas oficiales no llevan el título desnudo (owner, 21-dic) ---------
#
# Doctor Who era el caso vivo: la regla vieja (trackName == título exacto)
# descartaba las pistas reales. Formas verificadas en vivo contra el iTunes
# Search español: «Doctor Who (Opening Theme)» del álbum Doctor Who: Ghost
# Light (Original Television Soundtrack) y «Doctor Who (Original Theme from
# the TV Series...)» de la BBC Radiophonic Workshop.

def test_pick_strips_parenthetical_theme_noise():
    res = [track("Doctor Who (Opening Theme)",
                 "Doctor Who: Ghost Light (Original Television Soundtrack)",
                 "Mark Ayres", "2024")]
    out = M.pick_theme_song("Doctor Who", res, "2005")
    assert out["artist"] == "Mark Ayres"
    # la forma de la Radiophonic: el sufijo va dentro del paréntesis y la
    # señal la lleva el propio nombre del tema («Theme from»)
    res = [track("Doctor Who (Original Theme from the TV Series...)",
                 "Doctor Who at the BBC Radiophonic Workshop",
                 "BBC Radiophonic Workshop", "2011")]
    out = M.pick_theme_song("Doctor Who", res, "2005")
    assert out["artist"] == "BBC Radiophonic Workshop"


def test_pick_strips_dash_theme_tails():
    res = [track("Doctor Who - Opening Theme",
                 "Doctor Who (Original Television Soundtrack)",
                 "Delia Derbyshire", "1999")]
    assert M.pick_theme_song("Doctor Who", res)["artist"] == "Delia Derbyshire"
    res = [track("Doctor Who — Main Title", "Doctor Who (Original Series Score)",
                 "Segun Akinola", "2018")]
    assert M.pick_theme_song("Doctor Who", res)["artist"] == "Segun Akinola"


def test_pick_relaxed_rule_still_rejects_covers():
    # la señal sigue siendo el aduano: una versión sin pinta de banda sonora
    # no pasa aunque el nombre desnudo coincida (Giuseppe Ottaviani, Nerf
    # Herder, Parry Gripp viven todos de esto)
    res = [track("Doctor Who (Opening Theme)", "Trance Nation 2019",
                 "Giuseppe Ottaviani", "2019"),
           track("Doctor Who", "Nerf Herder", "Nerf Herder", "1996")]
    assert M.pick_theme_song("Doctor Who", res, "2005") == {}


def test_pick_official_album_beats_year_match():
    # el orden de puntuación (21-dic): álbum que EMPIEZA por el título
    # (banda sonora oficial) > año coincide > resto
    res = [track("Gargoyles", "The Gargoyles Album (Soundtrack)",
                 "Los de gira", "2016"),
           track("Gargoyles (Opening Theme)",
                 "Gargoyles (Original Television Soundtrack)",
                 "Mark Mancina", "2005")]
    # la segunda no coincide de año con la ficha (2016), pero su álbum es
    # la banda sonora: gana
    assert M.pick_theme_song("Gargoyles", res, "2016")["artist"] == "Mark Mancina"


# ---- el endpoint con caché -----------------------------------------------------

@pytest.fixture()
def client(monkeypatch):
    init_db()
    calls = {"itunes": []}

    def fake_itunes(params):
        calls["itunes"].append(dict(params))
        term = params.get("term", "")
        if "sin sintonía" in term.lower():
            # el título exacto existe como canción, pero el lanzamiento no
            # lleva ninguna señal de banda sonora: no es la sintonía
            return {"resultCount": 1, "results": [track(term, "Cualquier disco")]}
        return {"resultCount": 1,
                "results": [track(term, f"{term} (Original Series Score)",
                                  "Los de la partitura", "2016")]}

    def fake_tmdb(path, params, lang="en"):
        # el título lleva el id: cada test sondea su propia clave de caché
        if path.startswith("/tv/"):
            return {"name": f"Con sintonía {path.split('/')[2]}",
                    "first_air_date": "2016-01-01"}
        if path.startswith("/movie/"):
            return {"title": f"Sin sintonía {path.split('/')[2]}",
                    "release_date": "2020-01-01"}
        return {}

    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    monkeypatch.setattr(M, "_tmdb", fake_tmdb)
    monkeypatch.setattr(M, "_itunes", fake_itunes)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app), calls


def test_theme_endpoint_positive_and_negative(client):
    c, calls = client
    r = c.get("/api/tmdb/tv/66732/theme")
    assert r.status_code == 200
    out = r.json()
    assert out["url"] and out["artist"] == "Los de la partitura"
    # la peli homónima sin señal: {} normal, no error
    assert c.get("/api/tmdb/movie/550/theme").json() == {}
    assert len(calls["itunes"]) == 2


def test_theme_endpoint_positive_and_negative_are_both_cached(client):
    c, calls = client
    c.get("/api/tmdb/tv/66733/theme")
    c.get("/api/tmdb/tv/66733/theme")
    c.get("/api/tmdb/movie/551/theme")
    c.get("/api/tmdb/movie/551/theme")
    # un iTunes por título, positivo y negativo: la ficha no martillea en cada visita
    assert len(calls["itunes"]) == 2


def test_theme_endpoint_itunes_down_does_not_poison(client, monkeypatch):
    c, _ = client

    def dead(params):
        raise OSError("itunes down")

    monkeypatch.setattr(M, "_itunes", dead)
    assert c.get("/api/tmdb/tv/66734/theme").json() == {}
    # y el fallo NO quedó cacheado: revive iTunes, la ficha vuelve a sondear
    hits = []
    monkeypatch.setattr(M, "_itunes", lambda params: (hits.append(1) or {
        "results": [track(params["term"], "X (Soundtrack)", preview=True)]}))
    assert c.get("/api/tmdb/tv/66734/theme").json()["url"]
    assert len(hits) == 1


def test_theme_cache_expires(monkeypatch):
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    calls = []
    monkeypatch.setattr(M, "_itunes", lambda params: (calls.append(1) or {
        "results": [track("Caduca", "Caduca (Soundtrack)")]}))
    with Session(engine) as db:
        assert M.theme_song(db, "Caduca", "2020", "tv")["url"]
        assert M.theme_song(db, "Caduca", "2020", "tv")["url"]
        assert len(calls) == 1
        # envejecemos la marca: la siguiente visita vuelve a iTunes
        r = db.get(KV, "itunes:song:v2:tv:caduca:2020")
        r.value = json.dumps({"hit": {"url": "viejísima", "title": "x",
                                      "artist": "y"},
                              "ts": time.time() - M._THEME_TTL - 1})
        db.commit()
        assert M.theme_song(db, "Caduca", "2020", "tv")["url"].startswith("https://")
        assert len(calls) == 2


def test_theme_rides_with_the_enrichment(client):
    # la ficha pide la sintonía junto con el resto del enriquecimiento
    with Session(engine) as db:
        out = M.enrich(db, tmdb_id=66799, kind="tv")
    assert out["theme_song"]["artist"] == "Los de la partitura"


def test_theme_endpoint_bad_kind(client):
    c, _ = client
    assert c.get("/api/tmdb/people/66732/theme").status_code == 400
