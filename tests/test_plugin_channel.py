"""La ficha de canal: la paginación del `detail` (param `page`, detectado por
firma como el offset de browse) y la declaración `channel_meta`, que el core
se limita a reenviar — la SPA pinta el canal de ella o no lo pinta.

El contrato (owner, lote 3 del 16-dic): el listado de canal se corta donde el
plugin diga; mientras el plugin anuncie `episodes_more`, la vista ofrece
«cargar más» y pide la página siguiente con `page`. Un proveedor que no
pagina nunca ve el argumento."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import playback as PB
from vass import plugins as P
from vass.auth import require_user
from vass.routers import plugins as PR


class PagedProvider:
    """Canal que pagina su listado: detail(ref, page=0)."""
    id = "paged"
    title = "Paged"

    def __init__(self):
        self.calls = []

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": "mpv:x"}

    async def detail(self, ref, page=0):
        self.calls.append(page)
        return {"title": f"canal — página {page}",
                "channel_meta": {"handle": "@canal", "subscribers": 1930000,
                                 "videos": 4200},
                "episodes": [{"ref": f"e{page}", "title": f"vídeo {page}",
                              "upload_date": "20261210"}],
                "episodes_more": page < 2}


class PlainProvider:
    """El contrato viejo: detail(ref) a secas — no debe recibir page jamás."""
    id = "plain"
    title = "Plain"

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": "mpv:x"}

    async def detail(self, ref):
        return {"title": "sin paginar"}


def make_reg(*providers):
    reg = P.Registry()
    info = P.PluginInfo(id="hub")
    reg.plugins["hub"] = info
    for p in providers:
        reg.add_provider("hub", p, 1.0)
    return reg, info


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    monkeypatch.setattr(P, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


@pytest.fixture(autouse=True)
def clear_caches():
    PB._card_cache.clear()
    PB._qual_cache.clear()
    yield
    PB._card_cache.clear()
    PB._qual_cache.clear()


# --- la detección por firma ------------------------------------------------------

def test_accepts_page_by_signature():
    async def old(ref): ...
    async def new(ref, page=0): ...
    async def star(ref, *args): ...
    assert P._accepts_page(old) is False
    assert P._accepts_page(new) is True
    assert P._accepts_page(star) is True
    assert P._accepts_page(None) is False


@pytest.mark.asyncio
async def test_registry_passes_the_page_only_to_pagers():
    reg, _ = make_reg(PagedProvider(), PlainProvider())
    card = await reg.detail("paged", "ch:1", 2)
    assert card["title"] == "canal — página 2"
    # el proveedor viejo no recibe el argumento: ni TypeError ni sorpresa
    card = await reg.detail("plain", "r", 3)
    assert card == {"title": "sin paginar"}
    # page 0 es la primera página: no se molesta al pager con ella
    card = await reg.detail("paged", "ch:1")
    assert card["title"] == "canal — página 0"


# --- el endpoint -------------------------------------------------------------------

def test_detail_endpoint_forwards_the_page(monkeypatch):
    prov = PagedProvider()
    reg, _ = make_reg(prov)
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=paged&ref=ch:1&page=2").json()
    assert card["title"] == "canal — página 2"
    assert card["episodes"][0]["ref"] == "e2"
    assert prov.calls == [2]


def test_channel_declaration_rides_untouched(monkeypatch):
    # channel_meta, upload_date y episodes_more viajan tal cual: la SPA
    # pinta el canal de la declaración; el core no la toca
    reg, _ = make_reg(PagedProvider())
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=paged&ref=ch:1").json()
    assert card["channel_meta"] == {"handle": "@canal",
                                    "subscribers": 1930000, "videos": 4200}
    assert card["episodes"][0]["upload_date"] == "20261210"
    assert card["episodes_more"] is True


def test_detail_endpoint_clamps_negative_pages(monkeypatch):
    prov = PagedProvider()
    reg, _ = make_reg(prov)
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=paged&ref=ch:1&page=-5").json()
    assert card["title"] == "canal — página 0"
