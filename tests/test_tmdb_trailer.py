"""El tráiler de la ficha TMDB: la selección (pureza testeable, con el idioma
de la interfaz al frente — owner, 20-dic) y el endpoint con caché de
candidatos. Quien lo reproduce es un plugin que declara `ref_prefixes` — aquí
solo importa que la respuesta sea contenido, no marca."""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import metadata as M
from vass.auth import require_user
from vass.db import init_db
from vass.routers import series as SR


def vid(key, type_="Trailer", official=False, site="YouTube", name=None,
        lang=None):
    v = {"key": key, "type": type_, "official": official, "site": site,
         "name": name or f"{type_} {key}"}
    if lang:
        v["iso_639_1"] = lang
    return v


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


# ---- el idioma de la interfaz manda (owner, 20-dic) ---------------------------

def test_pick_prefers_the_interface_language():
    vids = [vid("en_of", official=True, lang="en"),
            vid("es_of", official=True, lang="es")]
    # con la interfaz en español, el tráiler español; en inglés, el inglés
    assert M.pick_trailer(vids, "es")["yt"] == "es_of"
    assert M.pick_trailer(vids, "en")["yt"] == "en_of"


def test_pick_language_order_official_lang_then_english_then_any():
    # el escalón del owner: official en el idioma → inglés → cualquier idioma,
    # y la oficialidad manda DENTRO de cada escalón
    assert M.pick_trailer([vid("es_no", lang="es"),
                           vid("en_of", official=True, lang="en")], "es")["yt"] == "en_of"
    assert M.pick_trailer([vid("es_no", lang="es"),
                           vid("fr_of", official=True, lang="fr")], "es")["yt"] == "fr_of"
    # sin tráiler en ningún idioma conocido, cualquier Trailer vale
    assert M.pick_trailer([vid("es_no", lang="es")], "de")["yt"] == "es_no"
    # antes Teaser que nada: sin Trailer, el Teaser sigue las mismas reglas
    assert M.pick_trailer([vid("te_en", "Teaser", lang="en"),
                           vid("te_es", "Teaser", True, lang="es")], "es")["yt"] == "te_es"


def test_pick_videos_without_language_keep_the_old_answer():
    # TMDB a veces no marca el idioma: esos vídeos viven en el escalón
    # "cualquier idioma" y la oficialidad decide, como siempre
    assert M.pick_trailer([vid("t1"), vid("ot", official=True)], "es")["yt"] == "ot"


# ---- la sonda de reproducibilidad (owner, 21-dic) ----------------------------
#
# El tráiler elegido puede ser un muro: YouTube lo lista en TMDB pero solo
# lo reproduce para adultos con sesión («Madrid, 1987», movie 84308, key
# 9SlxD4ZOXxc: «Este contenido tiene restricción de edad»). oEmbed no lo ve
# (200); lo ve la página watch: "playabilityStatus":{"status":"..."} — solo
# OK vale. Un fallo de red NO es veredicto (None): no envenena la caché.

def watch_page(status):
    """Una página watch simulada con el playabilityStatus que toque (la
    forma real va dentro de ytInitialPlayerResponse, con espacios)."""
    return (b'<!DOCTYPE html><html><script>var ytInitialPlayerResponse='
            b'{"playabilityStatus":{"status":"' + status.encode() +
            b'","reason":""}};</script></html>')


def test_probe_reads_the_watch_page(monkeypatch):
    for status, want in (("OK", True), ("LOGIN_REQUIRED", False),
                         ("AGE_CHECK_REQUIRED", False), ("UNPLAYABLE", False),
                         ("ERROR", False)):
        monkeypatch.setattr(M, "_yt_watch_page", lambda k, s=status: watch_page(s))
        assert M._yt_playable("k") is want


def test_probe_network_or_shape_failure_is_no_verdict(monkeypatch):
    def dead(key):
        raise OSError("youtube grumpy")

    monkeypatch.setattr(M, "_yt_watch_page", dead)
    assert M._yt_playable("k") is None          # sin veredicto: no veneno
    monkeypatch.setattr(M, "_yt_watch_page", lambda k: b"<html>cambio de forma</html>")
    assert M._yt_playable("k") is None


def test_pick_playable_walks_the_order(monkeypatch):
    # el escalón del idioma está bloqueado, el inglés pasa: el inglés gana
    probes = []

    def probe(key):
        probes.append(key)
        return {"es_of": False, "en_of": True}[key]

    monkeypatch.setattr(M, "_yt_playable", probe)
    vids = [vid("es_of", official=True, lang="es"),
            vid("en_of", official=True, lang="en")]
    assert M.pick_playable_trailer(vids, "es")["yt"] == "en_of"
    assert probes == ["es_of", "en_of"]         # una sonda por key, en orden


def test_pick_playable_all_walls_is_no_trailer(monkeypatch):
    monkeypatch.setattr(M, "_yt_playable", lambda k: False)
    vids = [vid("a"), vid("b")]
    assert M.pick_playable_trailer(vids) == {}


def test_pick_playable_network_hiccup_keeps_the_old_answer(monkeypatch):
    # sin red no hay veredicto: el primer candidato (la respuesta vieja) se
    # queda como último recurso — YouTube gruñón no deja la ficha sin tráiler
    answers = {"a": None, "b": None}
    monkeypatch.setattr(M, "_yt_playable", lambda k: answers[k])
    vids = [vid("a"), vid("b")]
    assert M.pick_playable_trailer(vids)["yt"] == "a"
    # pero un OK confirmado manda sobre un "no sé" previo
    answers["b"] = True
    assert M.pick_playable_trailer(vids)["yt"] == "b"


def test_trailer_order_is_picks_steps_in_order():
    # la pureza del orden: idioma oficial → inglés → cualquier → teaser → resto,
    # sin repetir keys; pick_trailer es su primer paso
    vids = [vid("te", "Teaser", lang="en"), vid("es_no", lang="es"),
            vid("en_of", official=True, lang="en"), vid("clip", "Clip")]
    order = [c["yt"] for c in M.trailer_order(vids, "es")]
    assert order == ["en_of", "es_no", "te", "clip"]
    assert M.pick_trailer(vids, "es")["yt"] == order[0]
    assert M.trailer_order([]) == []
    assert M.trailer_order([vid("v", site="Vimeo")]) == []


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
    monkeypatch.setattr(M, "_yt_playable", lambda key: True)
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
    monkeypatch.setattr(M, "_yt_playable", lambda key: True)
    calls = []
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: (
        calls.append(1) or {"results": [vid("nuevo")]}))
    with Session(engine) as db:
        assert M.tmdb_trailer(db, "movie", 999) == {"yt": "nuevo", "name": "Trailer nuevo"}
        assert M.tmdb_trailer(db, "movie", 999)["yt"] == "nuevo"
        assert len(calls) == 1
        # envejecemos la marca: la siguiente visita vuelve a TMDB
        r = db.get(KV, "tmdb:trailer:v4:movie:999:en")
        import json
        r.value = json.dumps({"videos": [vid("viejo")],
                              "chosen": {"yt": "viejo", "name": "Trailer viejo"},
                              "ts": time.time() - M._TRAILER_TTL - 1})
        db.commit()
        assert M.tmdb_trailer(db, "movie", 999)["yt"] == "nuevo"
        assert len(calls) == 2


def test_trailer_endpoint_language(monkeypatch):
    # TMDB /videos FILTRA por idioma (sondeado en vivo 20-dic): el endpoint
    # pide el idioma de la interfaz Y el inglés y fusiona candidatos; la
    # caché vive POR IDIOMA, así dos interfaces no se envenenan entre sí
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    calls = []

    def by_lang(path, params, lang="en"):
        calls.append(lang)
        if lang.startswith("es"):
            return {"results": [vid("esp", official=True, lang="es")]}
        return {"results": [vid("eng", official=True, lang="en")]}

    monkeypatch.setattr(M, "_tmdb", by_lang)
    monkeypatch.setattr(M, "_yt_playable", lambda key: True)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    c = TestClient(app)
    assert c.get("/api/tmdb/movie/1300/trailer",
                 params={"lang": "es"}).json()["yt"] == "esp"
    assert c.get("/api/tmdb/movie/1300/trailer",
                 params={"lang": "en"}).json()["yt"] == "eng"
    # el inglés no paga doble (una sola llamada); el español pagó la suya
    # más la del inglés de reserva: dos
    assert calls.count("en") == 2 and calls.count("es") == 1
    # y la segunda pregunta en cada idioma no paga TMDB: candidatos en caché
    n = len(calls)
    assert c.get("/api/tmdb/movie/1300/trailer",
                 params={"lang": "es"}).json()["yt"] == "esp"
    assert c.get("/api/tmdb/movie/1300/trailer",
                 params={"lang": "en"}).json()["yt"] == "eng"
    assert len(calls) == n


def test_trailer_endpoint_without_local_trailer_falls_to_english(monkeypatch):
    # el caso del owner al revés: interfaz en español, TMDB solo tiene el
    # tráiler en inglés → el escalón inglés gana (la ficha nunca se queda
    # sin tráiler por culpa del filtro de idioma)
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)

    def english_only(path, params, lang="en"):
        if lang.startswith("es"):
            return {"results": []}
        return {"results": [vid("eng", official=True, lang="en")]}

    monkeypatch.setattr(M, "_tmdb", english_only)
    monkeypatch.setattr(M, "_yt_playable", lambda key: True)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    c = TestClient(app)
    assert c.get("/api/tmdb/movie/1301/trailer",
                 params={"lang": "es"}).json()["yt"] == "eng"


def test_trailer_endpoint_interface_call_failing_is_survivable(monkeypatch):
    # si la llamada del idioma de la interfaz cae pero el inglés responde,
    # la ficha sale con el inglés; solo revienta si nada responde
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)

    def es_dead(path, params, lang="en"):
        if lang.startswith("es"):
            raise OSError("tmdb hiccup")
        return {"results": [vid("eng", official=True, lang="en")]}

    monkeypatch.setattr(M, "_tmdb", es_dead)
    monkeypatch.setattr(M, "_yt_playable", lambda key: True)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    c = TestClient(app)
    assert c.get("/api/tmdb/movie/1302/trailer",
                 params={"lang": "es"}).json()["yt"] == "eng"


def test_trailer_endpoint_bad_kind(client):
    c, _ = client
    assert c.get("/api/tmdb/people/550/trailer").status_code == 400


# ---- el muro de edad, de punta a punta (owner, 21-dic: «Madrid, 1987») --------

def test_trailer_endpoint_wall_gives_no_trailer_and_caches_it(monkeypatch):
    # el caso vivo: TMDB solo lista el tráiler restringido → la ficha se
    # queda sin tráiler (backdrop estático, sin botón roto) y la respuesta
    # se cachea: ni TMDB ni la sonda se repiten en cada visita
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: {
        "results": [vid("9SlxD4ZOXxc", official=True, name="Tráiler")]})
    probes = []

    def wall(key):
        probes.append(key)
        return False                      # LOGIN_REQUIRED en la vida real

    monkeypatch.setattr(M, "_yt_playable", wall)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    c = TestClient(app)
    assert c.get("/api/tmdb/movie/84308/trailer").json() == {}
    assert c.get("/api/tmdb/movie/84308/trailer").json() == {}
    assert probes == ["9SlxD4ZOXxc"]       # una sonda por key, no por visita


def test_trailer_endpoint_probe_choice_is_cached(monkeypatch):
    # la elección sonda-da se cachea JUNTO con los candidatos: la segunda
    # visita del día no paga ni TMDB ni YouTube
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: {
        "results": [vid("muro", official=True), vid("bueno")]})
    tmdb_calls, probes = [], []

    def counting_tmdb(*a, **k):
        tmdb_calls.append(1)
        return {"results": [vid("muro", official=True), vid("bueno")]}

    def probe(key):
        probes.append(key)
        return key == "bueno"

    monkeypatch.setattr(M, "_tmdb", counting_tmdb)
    monkeypatch.setattr(M, "_yt_playable", probe)
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    c = TestClient(app)
    assert c.get("/api/tmdb/movie/84309/trailer").json()["yt"] == "bueno"
    assert c.get("/api/tmdb/movie/84309/trailer").json()["yt"] == "bueno"
    assert len(tmdb_calls) == 1 and probes == ["muro", "bueno"]
