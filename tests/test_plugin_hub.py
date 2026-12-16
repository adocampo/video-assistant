"""Secciones de hub: el proveedor que declara sections()/section() obtiene su
tarjeta en la pestaña Plugins; el que no, sencillamente no aparece."""
import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import plugins as P
from vass.auth import require_user
from vass.routers import plugins as PR


class HubProvider:
    id = "tube"
    title = "Tube"

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def sections(self):
        return [{"id": "canales", "title": "Canales"},
                {"id": "favs", "title": "Tus vídeos"},
                "basura sin forma"]     # el core la filtra, no la pinta

    async def section(self, section_id, limit, offset=0):
        return [{"ref": f"{section_id}-{offset + i}", "title": f"Ítem {i}"}
                for i in range(min(limit, 3))]


class HalfHubProvider(HubProvider):
    id = "half"
    # sections() pero sin section(): una sección que no se puede rellenar
    # no es una sección

    section = None


class NoOffsetHub(HubProvider):
    id = "flat"

    async def section(self, section_id, limit):   # sin offset: no pagina
        return [{"ref": f"{section_id}-{i}"} for i in range(min(limit, 2))]


class ExplodingHub(HubProvider):
    id = "boom"

    async def sections(self):
        raise RuntimeError("el plugin revienta")


def make_reg(*providers):
    reg = P.Registry()
    info = P.PluginInfo(id="hub")
    reg.plugins["hub"] = info
    for p in providers:
        reg.add_provider("hub", p, 1.0)
    return reg, info


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


# ---- la declaración: tarjeta solo con los dos métodos ----------------------

def test_has_sections_needs_both_methods():
    reg, _ = make_reg(HubProvider(), HalfHubProvider())
    assert reg.has_sections("tube") is True
    assert reg.has_sections("half") is False      # sections() sin section()
    assert reg.has_sections("nadie") is False
    d = reg.status()[0]
    flags = {x["id"]: x["sections"] for x in d["providers_detail"]}
    assert flags == {"tube": True, "half": False}


# ---- registry.sections / registry.section ----------------------------------

def test_sections_shape_guarded():
    reg, _ = make_reg(HubProvider())
    out = asyncio.run(reg.sections("tube"))
    assert [s["id"] for s in out] == ["canales", "favs"]


def test_sections_unknown_and_broken_providers():
    reg, _ = make_reg(HubProvider(), ExplodingHub())
    try:
        asyncio.run(reg.sections("nadie"))
        assert False
    except LookupError as e:
        assert "unknown provider" in str(e)
    try:
        asyncio.run(reg.sections("boom"))
        assert False
    except LookupError as e:
        assert "unavailable" in str(e)


def test_section_items_and_offset_paging():
    reg, _ = make_reg(HubProvider(), NoOffsetHub())
    out = asyncio.run(reg.section("tube", "canales", 3, offset=2))
    assert [it["ref"] for it in out] == ["canales-2", "canales-3", "canales-4"]
    assert reg.section_pages("tube") is True
    assert reg.section_pages("flat") is False
    # un proveedor que no pagina: más allá de la primera página no hay nada
    assert asyncio.run(reg.section("flat", "x", 2, offset=2)) == []


def test_section_without_the_method():
    reg, _ = make_reg(HalfHubProvider())
    try:
        asyncio.run(reg.section("half", "x", 10))
        assert False
    except LookupError as e:
        assert "no hub sections" in str(e)


# ---- los endpoints ----------------------------------------------------------

def test_sections_endpoints(monkeypatch):
    reg, _ = make_reg(HubProvider(), HalfHubProvider())
    c = client_for(reg, monkeypatch)

    r = c.get("/api/plugins/hub/sections", params={"provider": "tube"})
    assert r.status_code == 200
    assert [s["id"] for s in r.json()["sections"]] == ["canales", "favs"]

    r = c.get("/api/plugins/hub/section",
              params={"provider": "tube", "id": "canales", "limit": 3})
    assert r.status_code == 200
    d = r.json()
    assert [it["ref"] for it in d["items"]] == ["canales-0", "canales-1", "canales-2"]
    assert d["more"] is True          # página llena y pagina por offset

    # página incompleta: more=false
    r = c.get("/api/plugins/hub/section",
              params={"provider": "tube", "id": "canales", "limit": 10})
    assert r.json()["more"] is False

    # el que solo declara media mitad: 404 con motivo
    assert c.get("/api/plugins/hub/sections",
                 params={"provider": "half"}).status_code == 404
    # proveedor de otro plugin: 404
    assert c.get("/api/plugins/otro/sections",
                 params={"provider": "tube"}).status_code == 404


def test_ref_prefixes_travel_in_status():
    # the declaration that lets the TMDB card hand its `yt:<id>` to whoever
    # resolves it: providers_detail carries it, absence means nothing
    class YtProvider(HubProvider):
        id = "yter"
        ref_prefixes = ["yt:"]

    reg, _ = make_reg(YtProvider(), HubProvider())
    flags = {x["id"]: x["ref_prefixes"] for x in reg.status()[0]["providers_detail"]}
    assert flags == {"yter": ["yt:"], "tube": []}


def test_sections_endpoints_respect_the_provider_switch(monkeypatch):
    # un proveedor apagado a mano tampoco enseña sus apartados
    reg, _ = make_reg(HubProvider())
    monkeypatch.setattr(P, "_providers_off", lambda: {"tube"})
    c = client_for(reg, monkeypatch)
    assert c.get("/api/plugins/hub/sections",
                 params={"provider": "tube"}).status_code == 404
    assert c.get("/api/plugins/hub/section",
                 params={"provider": "tube", "id": "canales"}).status_code == 404
