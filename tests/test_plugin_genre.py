"""El género en el contrato de browse: keyword OPCIONAL detectado por firma
(el patrón del offset). Un proveedor que lo declara filtra en origen y el
endpoint lo dice con `genre_filtered: true`; los proveedores viejos siguen
intactos — la bandera les dice a la SPA que corte ella por el campo de género
de las filas. Regla del owner (20-dic): los badges de género filtran también
a los plugins."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import plugins as P
from vass.auth import require_user
from vass.routers import plugins as PR


class GenreBrowser:
    """Contrato nuevo: browse(query, limit, offset=0, genre=None)."""
    id = "gen"
    title = "Con género"

    def __init__(self):
        self.seen = None

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def browse(self, query, limit, offset=0, genre=None):
        self.seen = {"query": query, "offset": offset, "genre": genre}
        items = [{"ref": f"g-{i}", "title": f"Sustos {i}", "genres": ["Terror"]}
                 for i in range(min(limit, 3))]
        if genre:
            items = [i for i in items
                     if genre.lower() in " ".join(i["genres"]).lower()]
        return items


class PlainBrowser:
    """Contrato viejo: browse(query, limit) — sin offset ni género."""
    id = "plain"
    title = "Viejo"

    def __init__(self):
        self.seen = None

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def browse(self, query, limit):
        self.seen = {"query": query}
        return [{"ref": "p-0", "title": "Sin datos de género"}]


class KwBrowser:
    """El género por **kwargs también cuenta como declarado."""
    id = "kw"
    title = "Kwargs"

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def browse(self, query, limit, **kw):
        return [{"ref": "k-0", "title": "x", "genres": [kw.get("genre") or ""]}]


def make_reg(monkeypatch):
    reg = P.Registry()
    info = P.PluginInfo(id="pg", manifest={})
    reg.plugins["pg"] = info
    gen, plain = GenreBrowser(), PlainBrowser()
    reg.add_provider("pg", gen, 5.0)
    reg.add_provider("pg", plain, 5.0)
    reg.add_provider("pg", KwBrowser(), 5.0)
    return reg, gen, plain


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


# ---- la detección por firma ------------------------------------------------

def test_accepts_genre_by_signature():
    async def with_genre(q, l, offset=0, genre=None): ...
    async def kwonly(q, l, *, genre=None): ...
    async def kwargs(q, l, **kw): ...
    async def without(q, l, offset=0): ...
    async def plain(q, l): ...
    assert P._accepts_genre(with_genre)
    assert P._accepts_genre(kwonly)
    assert P._accepts_genre(kwargs)
    assert not P._accepts_genre(without)
    assert not P._accepts_genre(plain)
    assert not P._accepts_genre(None)


def test_browse_honors_genre_flag(monkeypatch):
    reg, _, _ = make_reg(monkeypatch)
    assert reg.browse_honors_genre("gen") is True
    assert reg.browse_honors_genre("kw") is True
    assert reg.browse_honors_genre("plain") is False
    assert reg.browse_honors_genre("nope") is False


# ---- el registro pasa el género solo a quien lo declara --------------------

@pytest.mark.asyncio
async def test_genre_reaches_the_declaring_provider(monkeypatch):
    reg, gen, plain = make_reg(monkeypatch)
    items = await reg.browse("gen", None, 5, 0, "Terror")
    assert [i["ref"] for i in items] == ["g-0", "g-1", "g-2"]
    assert gen.seen == {"query": None, "offset": 0, "genre": "Terror"}
    # sin género pedido, la palabra clave no viaja (defecto del proveedor)
    await reg.browse("gen", "sustos", 5, 3)
    assert gen.seen == {"query": "sustos", "offset": 3, "genre": None}


@pytest.mark.asyncio
async def test_old_provider_untouched_by_the_genre(monkeypatch):
    reg, _, plain = make_reg(monkeypatch)
    # el género pedido no rompe al viejo: se llama con la firma de siempre
    items = await reg.browse("plain", None, 5, 0, "Terror")
    assert [i["ref"] for i in items] == ["p-0"]
    assert plain.seen == {"query": None}


@pytest.mark.asyncio
async def test_kwargs_provider_receives_the_genre_kwarg(monkeypatch):
    reg = P.Registry()
    info = P.PluginInfo(id="kw", manifest={})
    reg.plugins["kw"] = info
    reg.add_provider("kw", KwBrowser(), 5.0)
    items = await reg.browse("kw", None, 5, 0, "Acción")
    assert items[0]["genres"] == ["Acción"]


# ---- el endpoint: la bandera genre_filtered --------------------------------

def test_endpoint_genre_filtered_true_for_declaring_provider(monkeypatch):
    reg, gen, _ = make_reg(monkeypatch)
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/browse/gen?genre=Terror&limit=3")
    assert r.status_code == 200
    body = r.json()
    assert body["genre_filtered"] is True
    assert [i["ref"] for i in body["items"]] == ["g-0", "g-1", "g-2"]
    assert gen.seen["genre"] == "Terror"


def test_endpoint_genre_filtered_false_for_old_provider(monkeypatch):
    reg, _, plain = make_reg(monkeypatch)
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/browse/plain?genre=Terror&limit=3")
    assert r.status_code == 200
    body = r.json()
    # el viejo no filtra: las filas vienen tal cual y la SPA corta
    assert body["genre_filtered"] is False
    assert body["items"][0]["ref"] == "p-0"
    assert plain.seen == {"query": None}


def test_endpoint_without_genre_says_nothing_filtered(monkeypatch):
    reg, gen, _ = make_reg(monkeypatch)
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/browse/gen?limit=3")
    assert r.status_code == 200
    assert r.json()["genre_filtered"] is False
    assert gen.seen["genre"] is None
