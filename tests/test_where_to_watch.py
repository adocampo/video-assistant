"""Where-to-watch: TMDB's watch/providers married to the VA plugins.

The owner's ask (27-dic): tell, fast, whether a card lives in a streaming
service the house has a plugin for — Seerr sees Netflix but not rtve/Pluto/
Runtime because it only reads `flatrate`; the core reads every package. The
country is a setting (a Polish plugin wants Poland's Netflix, not Spain's),
and the TMDB-provider→plugin map is declared by the plugins themselves
(`tmdb_providers`), never hardcoded here."""
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import metadata as M
from vass import plugins as P
from vass.auth import require_user
from vass.db import KV, engine, init_db
from vass.routers import series as SR


def _pack():
    """A Spain-shaped answer: Netflix flatrate, rtve free, Runtime ads,
    Apple buy — and Netflix again under ads (the dedup test)."""
    return {"results": {"ES": {
        "flatrate": [{"provider_id": 8, "provider_name": "Netflix",
                      "logo_path": "/net.jpg"}],
        "free": [{"provider_id": 541, "provider_name": "rtve",
                  "logo_path": "/rtve.jpg"}],
        "ads": [{"provider_id": 1875, "provider_name": "Runtime",
                 "logo_path": "/rt.jpg"},
                {"provider_id": 8, "provider_name": "Netflix Ads",
                 "logo_path": "/net.jpg"}],
        "buy": [{"provider_id": 2, "provider_name": "Apple TV Store"}],
    }}}


@pytest.fixture()
def db():
    init_db()
    from sqlmodel import Session
    with Session(engine) as s:
        yield s
    with Session(engine) as s:
        from sqlmodel import delete
        s.exec(delete(KV).where(KV.key.like("tmdb:where:%")))
        s.commit()


# ---- the flattening -----------------------------------------------------------

def test_where_flattens_packages_in_reading_order(db, monkeypatch):
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    calls = []
    monkeypatch.setattr(M, "_tmdb", lambda p, q, lang="en": (
        calls.append(p) or _pack()))
    out = M.where_to_watch(db, "movie", 403499, "ES")
    assert [s["provider_id"] for s in out] == [8, 541, 1875, 2]
    assert out[0]["pkg"] == "flatrate" and out[1]["pkg"] == "free"
    assert out[1]["logo"] == "https://image.tmdb.org/t/p/original/rtve.jpg"
    assert calls == ["/movie/403499/watch/providers"]


def test_where_is_cached_and_ages(db, monkeypatch):
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    calls = []
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: (calls.append(1) or _pack()))
    assert len(M.where_to_watch(db, "movie", 1, "ES")) == 4
    assert len(M.where_to_watch(db, "movie", 1, "ES")) == 4
    assert len(calls) == 1                       # the second visit is free
    r = db.get(KV, "tmdb:where:movie:1:ES")
    r.value = json.dumps({"ts": time.time() - M.WHERE_TTL - 1, "services": []})
    db.commit()
    assert len(M.where_to_watch(db, "movie", 1, "ES")) == 4   # aged: TMDB again
    assert len(calls) == 2


def test_where_unknown_country_falls_back_and_is_its_own_cache(db, monkeypatch):
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    seen = []

    def by_country(path, params, lang="en"):
        seen.append(path)
        return {"results": {"US": {"flatrate": [
            {"provider_id": 8, "provider_name": "Netflix"}]}}}

    monkeypatch.setattr(M, "_tmdb", by_country)
    out = M.where_to_watch(db, "movie", 2, "PL")     # TMDB has no PL shelf here
    assert [s["provider_id"] for s in out] == [8]    # honest fallback to US
    assert M.where_to_watch(db, "movie", 2, "ES")    # a different country…
    assert len(seen) == 2                            # …is its own cache entry


def test_where_without_key_or_kind_is_empty(db, monkeypatch):
    monkeypatch.setattr(M, "tmdb_configured", lambda: False)
    assert M.where_to_watch(db, "movie", 1, "ES") == []


# ---- the provider→plugin map (declared, never hardcoded) -----------------------


class _Prov:
    def __init__(self, id, media="", tmdb=()):
        self.id = id
        self.title = f"Prov {id}"
        if media:
            self.media = media
        if tmdb:
            self.tmdb_providers = tmdb


def _reg(*provs):
    reg = P.Registry()
    info = P.PluginInfo(id="pl")
    reg.plugins["pl"] = info
    for p in provs:
        reg.add_provider("pl", p, 1.0)
    return reg


def test_where_map_filters_by_kind_and_declaration():
    reg = _reg(_Prov("peli", media="movie", tmdb=(541,)),
               _Prov("serie", media="show", tmdb=(541,)),
               _Prov("sin-media", tmdb=(8,)))       # va-tve style: no media
    assert [v["provider"] for v in reg.where_map("movie")[541]] == ["peli"]
    assert [v["provider"] for v in reg.where_map("tv")[541]] == ["serie"]
    # a provider without media answers whatever kind it was declared on
    assert [v["provider"] for v in reg.where_map("movie")[8]] == ["sin-media"]
    assert [v["provider"] for v in reg.where_map("tv")[8]] == ["sin-media"]
    assert reg.where_map("movie").get(999) is None


# ---- the endpoints --------------------------------------------------------------


class _FakeReg:
    def __init__(self, mapping=None, items=None):
        self._map = mapping or {541: [{"provider": "tve_movies",
                                       "plugin_id": "va_tve",
                                       "plugin": "RTVE", "title": "RTVE Play"}]}
        self._items = items or []

    def where_map(self, kind):
        return self._map

    async def search_in(self, provider, query, limit=10):
        return self._items


@pytest.fixture()
def client(monkeypatch):
    init_db()
    monkeypatch.setattr(M, "tmdb_configured", lambda: True)
    monkeypatch.setattr(M, "_tmdb", lambda *a, **k: _pack())
    monkeypatch.setattr(SR, "registry", _FakeReg())
    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    yield TestClient(app)
    # the open-endpoint remembers refs under the TMDB id (the card's memory):
    # a test's memory must not answer the next test's first click
    from sqlmodel import Session, delete
    with Session(engine) as s:
        s.exec(delete(KV).where(KV.key.like("tmdb:openref:%")))
        s.commit()


def test_where_endpoint_annotates_the_va_match(client):
    r = client.get("/api/tmdb/where/movie/403499")
    assert r.status_code == 200
    d = r.json()
    assert d["country"] == "ES"
    by_id = {s["provider_id"]: s for s in d["services"]}
    assert by_id[541]["va"] and by_id[541]["va"][0]["provider"] == "tve_movies"
    assert by_id[8]["va"] == []          # Netflix here has no plugin declared
    assert by_id[541]["pkg"] == "free"


def test_where_endpoint_bad_kind(client):
    assert client.get("/api/tmdb/where/people/9").status_code == 400


def test_where_batch_only_answers_mine(client):
    r = client.post("/api/tmdb/where/batch", json={"items": [
        {"kind": "movie", "tmdb_id": 1},
        {"kind": "movie", "tmdb_id": 2},
        {"kind": "tv", "tmdb_id": 3},
        {"kind": "bogus", "tmdb_id": 4},          # junk: dropped
    ]})
    where = r.json()["where"]
    # every kind answers with rtve (the fake map only fronts 541)
    assert set(where) == {"movie:1", "movie:2", "tv:3"}
    assert where["movie:1"][0]["provider_id"] == 541


def test_where_open_lands_in_the_plugin(client, monkeypatch):
    items = [{"ref": "vod:777", "title": "No culpes al karma de lo que te "
              "pasa por gilipollas", "year": 2022, "poster": "http://p/1.jpg"}]
    monkeypatch.setattr(SR, "registry", _FakeReg(items=items))
    r = client.get("/api/tmdb/where/movie/403499/open",
                   params={"provider_id": 541,
                           "title": "No culpes al karma de lo que te pasa "
                                    "por gilipollas", "year": "2022"})
    f = r.json()["found"]
    assert f["ref"] == "vod:777" and f["plugin_id"] == "va_tve"
    assert f["poster"] == "http://p/1.jpg"


def test_where_open_year_guard_sends_the_search(client, monkeypatch):
    # the plugin answers a homonym from another year: the honest answer is
    # the search tab, not a wrong play
    items = [{"ref": "vod:1", "title": "No culpes al karma", "year": 1990}]
    monkeypatch.setattr(SR, "registry", _FakeReg(items=items))
    r = client.get("/api/tmdb/where/movie/403499/open",
                   params={"provider_id": 541,
                           "title": "No culpes al karma", "year": "2022"})
    d = r.json()
    assert d["found"] is None and d["search"] == "No culpes al karma"


def test_where_open_unknown_provider_is_404(client):
    r = client.get("/api/tmdb/where/movie/1/open",
                   params={"provider_id": 999, "title": "x"})
    assert r.status_code == 404


def test_where_open_remembers_the_ref(client, monkeypatch):
    # the owner's ask (27-dic): the click goes to the ficha, not to the
    # search — and the second click doesn't even search: the card keeps its
    # own map of where each title lives in the house (tmdb:openref:…)
    calls = []

    class CountingReg(_FakeReg):
        async def search_in(self, provider, query, limit=10):
            calls.append(query)
            return self._items

    items = [{"ref": "vod:777", "title": "No culpes al karma de lo que te "
              "pasa por gilipollas", "year": 2022}]
    monkeypatch.setattr(SR, "registry", CountingReg(items=items))
    params = {"provider_id": 541,
              "title": "No culpes al karma de lo que te pasa por gilipollas",
              "year": "2022"}
    assert client.get("/api/tmdb/where/movie/403499/open",
                      params=params).json()["found"]["ref"] == "vod:777"
    r2 = client.get("/api/tmdb/where/movie/403499/open", params=params)
    assert r2.json()["found"]["ref"] == "vod:777"
    assert len(calls) == 1          # the second visit is the card's memory


def test_where_open_second_arrow_is_the_original_title(client, monkeypatch):
    # the card speaks Spanish, the catalog speaks the original: when the
    # title query finds nothing, TMDB's original_title gets its turn
    seen = []

    class OrigReg(_FakeReg):
        def __init__(self):
            super().__init__(mapping={8: [{"provider": "nfl_x",
                                           "plugin_id": "va_nfl",
                                           "plugin": "Netflix",
                                           "title": "Netflix"}]},
                             items=[{"ref": "nfl:9", "title": "Celular",
                                     "year": 2024}])

        async def search_in(self, provider, query, limit=10):
            seen.append(query)
            return self._items if query == "Celular" else []

    monkeypatch.setattr(SR, "registry", OrigReg())
    monkeypatch.setattr(SR, "_original_title", lambda db, kind, tid: "Celular")
    r = client.get("/api/tmdb/where/movie/9759/open",
                   params={"provider_id": 8, "title": "Cell 798",
                           "year": "2024"})
    assert r.json()["found"]["ref"] == "nfl:9"
    assert seen == ["Cell 798", "Celular"]
