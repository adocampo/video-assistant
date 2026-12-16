"""La ficha de un proveedor sin detail(): lo que su resolve anuncia.

El owner quiere la DESCRIPCION del video en la ficha de plugin; el lane del
plugin anuncia `description` (y duración, carátula y pistas con sidecar vtt)
desde su resolve. El core la convierte en una tarjeta con la forma habitual
y el endpoint la sirve cuando el proveedor no pinta la suya.
"""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import playback as PB
from vass import plugins as P
from vass.auth import require_user
from vass.routers import plugins as PR


class AnnounceProvider:
    """Sin detail(): la ficha sale del anuncio del resolve."""
    id = "tube"
    title = "Tube"

    def __init__(self):
        self.resolves = 0

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        self.resolves += 1
        return {"url": f"mpv:{ref}",
                "title": "El vídeo", "thumbnail": "https://x/t.jpg",
                "duration": 1224,
                "description": "La descripción de verdad del vídeo.",
                "subs": [{"name": "Español", "lang": "es", "default": True,
                          "vtt": "/sidecar/es.vtt"}]}


class DetailProvider(AnnounceProvider):
    id = "carded"

    async def detail(self, ref):
        return {"title": "detail manda", "synopsis": "la suya"}


def make_reg(*providers):
    reg = P.Registry()
    info = P.PluginInfo(id="hub")
    reg.plugins["hub"] = info
    for p in providers:
        reg.add_provider("hub", p, 1.0)
    return reg, info


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    # announced_card imports the registry from vass.plugins at call time
    monkeypatch.setattr(P, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


@pytest.fixture(autouse=True)
def clear_card_cache():
    PB._card_cache.clear()
    yield
    PB._card_cache.clear()


# ---- el registro: quién pinta su ficha ---------------------------------------

def test_has_detail_only_with_the_method():
    reg, _ = make_reg(AnnounceProvider(), DetailProvider())
    assert reg.has_detail("tube") is False
    assert reg.has_detail("carded") is True
    assert reg.has_detail("nadie") is False


# ---- announced_card -----------------------------------------------------------

def test_announced_card_shape(monkeypatch):
    reg, _ = make_reg(AnnounceProvider())
    monkeypatch.setattr(P, "registry", reg)
    card = asyncio.run(PB.announced_card("tube", "yt:abc"))
    assert card["title"] == "El vídeo"
    assert card["poster"] == "https://x/t.jpg"
    assert card["duration_ms"] == 1224 * 1000
    assert card["synopsis"] == "La descripción de verdad del vídeo."
    # las pistas viajan con la forma que la ficha lee (language además de lang)
    assert card["subtitles"][0]["language"] == "es"
    assert card["subtitles"][0]["vtt"] == "/sidecar/es.vtt"


def test_announced_card_cached_per_ref(monkeypatch):
    reg, _ = make_reg(AnnounceProvider())
    monkeypatch.setattr(P, "registry", reg)
    prov = reg.plugins["hub"].reg.providers["tube"][0]
    asyncio.run(PB.announced_card("tube", "yt:abc"))
    asyncio.run(PB.announced_card("tube", "yt:abc"))
    assert prov.resolves == 1        # la segunda visita no paga extracción
    # otro ref sí pregunta
    asyncio.run(PB.announced_card("tube", "yt:def"))
    assert prov.resolves == 2


def test_announced_card_dead_provider(monkeypatch):
    reg, _ = make_reg(AnnounceProvider())
    monkeypatch.setattr(P, "registry", reg)
    monkeypatch.setattr(P, "_providers_off", lambda: {"tube"})
    with pytest.raises(LookupError):
        asyncio.run(PB.announced_card("tube", "yt:abc"))


def test_announced_card_without_announce_is_thin(monkeypatch):
    class Bare:
        id = "bare"
        title = "Bare"

        async def search(self, q, l):
            return []

        async def resolve(self, ref):
            return {"url": "mpv:x"}

    reg, _ = make_reg(Bare())
    monkeypatch.setattr(P, "registry", reg)
    card = asyncio.run(PB.announced_card("bare", "x"))
    assert card["title"] == "x"          # el ref, nunca vacío
    assert "synopsis" not in card
    assert "subtitles" not in card


# ---- el endpoint ---------------------------------------------------------------

def test_detail_endpoint_falls_back_to_the_announce(monkeypatch):
    reg, _ = make_reg(AnnounceProvider(), DetailProvider())
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/hub/detail", params={"provider": "tube", "ref": "yt:abc"})
    assert r.status_code == 200
    assert r.json()["synopsis"] == "La descripción de verdad del vídeo."
    # con detail(), la suya manda
    r = c.get("/api/plugins/hub/detail", params={"provider": "carded", "ref": "x"})
    assert r.json()["title"] == "detail manda"
    # proveedor de otro plugin: 404
    assert c.get("/api/plugins/otro/detail",
                 params={"provider": "tube", "ref": "x"}).status_code == 404
