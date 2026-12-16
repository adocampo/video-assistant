"""Capacidades declaradas en el manifest: `capabilities.browse: false` baja
al plugin de los listados de fuentes sin tocarle nada más. Regla genérica por
declaración — el core no conoce ninguna marca."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import plugins as P
from vass.auth import require_user
from vass.routers import plugins as PR


class GridProvider:
    id = "grid"
    title = "Rejilla"

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def browse(self, query, limit, offset=0):
        return [{"ref": f"g-{i}", "title": f"Ítem {i}"}
                for i in range(min(limit, 3))]


def make_reg(manifest=None):
    reg = P.Registry()
    info = P.PluginInfo(id="cap", manifest=dict(manifest or {}))
    reg.plugins["cap"] = info
    reg.add_provider("cap", GridProvider(), 1.0)
    return reg, info


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


# ---- la declaración -----------------------------------------------------

def test_default_is_navigable():
    reg, info = make_reg()
    assert P.declares_navigable(info) is True
    assert info.public()["navigable"] is True
    assert info.public()["capabilities"] == {}
    assert reg.navigable("grid") is True


def test_explicit_false_opts_out():
    reg, info = make_reg({"capabilities": {"browse": False}})
    assert P.declares_navigable(info) is False
    assert info.public()["navigable"] is False
    assert info.public()["capabilities"] == {"browse": False}
    assert reg.navigable("grid") is False


@pytest.mark.parametrize("junk", ["no", 0, None, [], {"browse": "false"}])
def test_only_an_explicit_false_opts_out(junk):
    # garbage in the manifest rides the default: the declaration is opt-out,
    # a plugin never loses its sources by a typo
    reg, info = make_reg({"capabilities": junk})
    assert P.declares_navigable(info) is True


# ---- status: lo que ve la SPA --------------------------------------------

def test_status_reflects_the_declaration():
    reg, info = make_reg({"capabilities": {"browse": False}})
    d = reg.status()[0]
    assert d["navigable"] is False
    # effective browsability: has browse() but the plugin opted out → False
    assert d["providers_detail"][0]["browsable"] is False
    # and with the declaration absent it's True (the method is there)
    info.manifest = {}
    assert reg.status()[0]["providers_detail"][0]["browsable"] is True


# ---- browsable(): el listado interno sigue viéndolo (nowon lo sondea) -----

def test_browsable_carries_the_flag_but_keeps_the_provider():
    # the Discover row samples the plugin's live channels through browse();
    # the declaration silences the SOURCE listings, not the dispatcher
    reg, info = make_reg({"capabilities": {"browse": False}})
    out = reg.browsable()
    assert [b["id"] for b in out] == ["grid"]
    assert out[0]["navigable"] is False
    info.manifest = {}
    assert reg.browsable()[0]["navigable"] is True


# ---- el endpoint de rejilla: 404 para el que no es fuente navegable -------

def test_browse_endpoint_respects_the_declaration(monkeypatch):
    reg, info = make_reg({"capabilities": {"browse": False}})
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/browse/grid")
    assert r.status_code == 404
    assert "not a navigable source" in r.json()["detail"]
    # sin la declaración, la misma rejilla responde
    info.manifest = {}
    r = c.get("/api/plugins/browse/grid")
    assert r.status_code == 200
    assert len(r.json()["items"]) == 3
    # proveedor inexistente: el 404 de siempre (unknown provider)
    r = c.get("/api/plugins/browse/nadie")
    assert r.status_code == 404
    assert "unknown provider" in r.json()["detail"]


# ---- la raíz de Navegar (/api/browse): sin nombres hardcodeados ----------

def test_browse_root_skips_non_navigable(monkeypatch):
    from sqlmodel import Session

    from vass.db import get_session, init_db
    from vass.routers import sources as SR

    init_db()
    reg, info = make_reg({"capabilities": {"browse": False}})
    monkeypatch.setattr(P, "registry", reg)

    def _session():
        with Session(P.engine) as db:
            yield db

    app = FastAPI()
    app.include_router(SR.router)
    app.dependency_overrides[require_user] = lambda: None
    app.dependency_overrides[get_session] = _session
    c = TestClient(app)

    ids = [x["id"] for x in c.get("/api/browse").json() if x["kind"] == "plugin"]
    assert "grid" not in ids
    info.manifest = {}
    ids = [x["id"] for x in c.get("/api/browse").json() if x["kind"] == "plugin"]
    assert "grid" in ids
