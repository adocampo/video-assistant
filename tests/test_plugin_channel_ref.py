"""El canal de la ficha de plugin (owner, 18-dic): `channel_ref` +
`channel_name` anunciados en el `resolve` llegan hasta la ficha — también a
la que el plugin pinta con su `detail()` propia, que el core los injerta
(misma caché que las `qualities`, una extracción por ref). Con ref el nombre
del canal es una puerta; sin ref no hay ni puerta ni invento. Todo con
registry falso, sin red."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vass import playback as PB
from vass import plugins as P
from vass.auth import require_user


class ChanProvider:
    """Sin detail(): la ficha sale del anuncio, canal incluido."""
    id = "tube"
    title = "Tube"

    def __init__(self):
        self.resolves = 0

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        self.resolves += 1
        return {"url": f"http://origin/{ref}.m3u8", "title": "Un vídeo",
                "channel_ref": "ch:UC1", "channel_name": "Maxinomics",
                "file": {"container": "hls", "video_codec": "H.264",
                         "resolutions": [720, 480]}}


class CardChanProvider(ChanProvider):
    """Con detail() propia sin canal: el core se lo injerta del resolve."""
    id = "carded"

    async def detail(self, ref):
        return {"title": "La ficha del plugin"}


class OwnCardProvider(ChanProvider):
    """La detail() ya anuncia su canal: el resolve no lo pisa."""
    id = "own"

    async def detail(self, ref):
        return {"title": "Con canal propio", "channel_ref": "ch:propio",
                "channel_name": "El suyo"}


class NoChanProvider(ChanProvider):
    """Un resolve sin canal: la ficha no inventa ni puerta ni nombre."""
    id = "plain"

    async def resolve(self, ref):
        return {"url": "http://origin/x", "title": "Sin canal"}


class CardDead(ChanProvider):
    """detail() viva sobre resolve muerto: ficha en pie, sin puerta."""
    id = "carddead"

    async def detail(self, ref):
        return {"title": "La ficha del plugin"}

    async def resolve(self, ref):
        raise LookupError("ya hay otro vídeo sonando")


class OwnFileProvider(ChanProvider):
    """La detail() ya anuncia su `file`: el resolve no la pisa."""
    id = "ownfile"

    async def detail(self, ref):
        return {"title": "Con archivo propio", "channel_ref": "ch:x",
                "file": {"container": "mp4"}}


def make_reg(*providers):
    reg = P.Registry()
    reg.plugins["hub"] = P.PluginInfo(id="hub")
    for p in providers:
        reg.add_provider("hub", p, 1.0)
    return reg


@pytest.fixture(autouse=True)
def clear_caches():
    PB._card_cache.clear()
    PB._qual_cache.clear()
    yield
    PB._card_cache.clear()
    PB._qual_cache.clear()


def plugin_client(reg, monkeypatch):
    from vass.routers import plugins as PR
    monkeypatch.setattr(PR, "registry", reg)
    monkeypatch.setattr(P, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


def test_announced_card_carries_the_channel(monkeypatch):
    c = plugin_client(make_reg(ChanProvider()), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=tube&ref=x").json()
    assert card["channel_ref"] == "ch:UC1"
    assert card["channel_name"] == "Maxinomics"


def test_detail_gets_the_channel_grafted_once(monkeypatch):
    # la ficha la pinta el plugin; el canal viaja del resolve, una sola vez
    prov = CardChanProvider()
    c = plugin_client(make_reg(prov), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert card["channel_ref"] == "ch:UC1"
    assert card["channel_name"] == "Maxinomics"
    again = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert again["channel_ref"] == "ch:UC1"
    assert prov.resolves == 1


def test_detail_channel_survives_its_own(monkeypatch):
    c = plugin_client(make_reg(OwnCardProvider()), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=own&ref=x").json()
    assert card["channel_ref"] == "ch:propio"
    assert card["channel_name"] == "El suyo"


def test_no_channel_announced_no_door(monkeypatch):
    c = plugin_client(make_reg(NoChanProvider()), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=plain&ref=x").json()
    assert "channel_ref" not in card
    assert "channel_name" not in card


def test_dead_resolve_announces_nothing(monkeypatch):
    class Dead(ChanProvider):
        id = "dead"

        async def resolve(self, ref):
            raise LookupError("guarda del plugin")
    c = plugin_client(make_reg(Dead()), monkeypatch)
    r = c.get("/api/plugins/hub/detail?provider=dead&ref=x")
    assert r.status_code == 404
    # y para una ficha que ya se pinta sola, el resolve muerto es silencio
    c2 = plugin_client(make_reg(CardDead()), monkeypatch)
    card = c2.get("/api/plugins/hub/detail?provider=carddead&ref=x").json()
    assert card["title"] == "La ficha del plugin"
    assert "channel_ref" not in card


def test_announced_card_carries_the_file_facts(monkeypatch):
    # una ficha sin detail(): los hechos del archivo viajan del resolve
    c = plugin_client(make_reg(ChanProvider()), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=tube&ref=x").json()
    assert card["file"]["video_codec"] == "H.264"
    assert card["file"]["resolutions"] == [720, 480]


def test_file_grafted_onto_detail_once(monkeypatch):
    # «Detalles del archivo» lee el `file` del resolve: el core lo injerta
    # en la ficha que se pinta sola, una sola extracción
    prov = CardChanProvider()
    c = plugin_client(make_reg(prov), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert card["file"]["video_codec"] == "H.264"
    assert card["file"]["resolutions"] == [720, 480]
    again = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert again["file"]["container"] == "hls"
    assert prov.resolves == 1


def test_detail_file_survives_its_own(monkeypatch):
    c = plugin_client(make_reg(OwnFileProvider()), monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=ownfile&ref=x").json()
    assert card["file"] == {"container": "mp4"}
