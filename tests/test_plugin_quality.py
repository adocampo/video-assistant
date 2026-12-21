"""El selector de resolución de la ficha de plugin: la escalera que el resolve
anuncia (`qualities`) y la elección que vuelve como `?q=` en la url del master.

El contrato (va-yt 0.7.0, owner 16-dic): un resolve con master HLS anuncia
solo las alturas que el relay ofrece de verdad; la ficha cuelga de ahí su
selector y al reproducir el core añade `?q=<altura>` elegido a la url del
master (el relay sube el peldaño de entrada de la escalera). Sin anuncio,
ni selector ni `?q=`: el suelo del plugin manda. La elección se persiste por
usuario como las pistas (KV playpref). Todo con registry falso, sin red."""
import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, delete

from vass import playback as PB
from vass import plugins as P
from vass.auth import require_user
from vass.db import KV, User, engine
from vass.routers import plugins as PR
from vass.routers import watch as WR


class QualityProvider:
    """Sin detail(): ficha desde el anuncio, con escalera de calidades
    (incluida basura que el core debe sanear: repetidas, fuera de orden)."""
    id = "tube"
    title = "Tube"

    def __init__(self):
        self.resolves = 0

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        self.resolves += 1
        return {"url": f"http://origin/{ref}.m3u8",
                "qualities": [{"q": 480, "label": "480p"}, {"q": 240},
                              {"q": 240}, {"q": "nope"}, "basura",
                              {"q": -1}, {"q": 720, "label": "720p"}]}


class CardQualityProvider(QualityProvider):
    """Con detail() propia: la ficha la pinta el plugin y el core le injerta
    la escalera del resolve."""
    id = "carded"

    async def detail(self, ref):
        return {"title": "La ficha del plugin", "synopsis": "la suya"}


class DeadQualityProvider(QualityProvider):
    """Con detail() pero un resolve que muere: la ficha sigue en pie, sin
    selector (un resolve que no contesta no anuncia nada)."""
    id = "guarded"

    async def detail(self, ref):
        return {"title": "Ficha a pesar de todo"}

    async def resolve(self, ref):
        raise LookupError("ya hay otro vídeo sonando")


def make_reg(*providers):
    reg = P.Registry()
    info = P.PluginInfo(id="hub")
    reg.plugins["hub"] = info
    for p in providers:
        reg.add_provider("hub", p, 1.0)
    return reg, info


def client_for(reg, monkeypatch):
    monkeypatch.setattr(PR, "registry", reg)
    # announced_card/announced_qualities_for import the registry at call time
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


# --- el saneo de la escalera ---------------------------------------------------

def test_announced_qualities_sanitizes():
    qs = PB.announced_qualities({"qualities": [{"q": 480, "label": "480p"},
                                               {"q": 240}, {"q": 240},
                                               {"q": "nope"}, "basura",
                                               {"q": -1}, {"q": 720}]})
    # ascendente, sin duplicados ni basura; la label que falta se pone sola
    assert qs == [{"q": 240, "label": "240p"}, {"q": 480, "label": "480p"},
                  {"q": 720, "label": "720p"}]
    assert PB.announced_qualities({}) == []
    assert PB.announced_qualities({"qualities": "no es lista"}) == []


# --- la ficha: quién anuncia la escalera ---------------------------------------

def test_announced_card_carries_the_ladder(monkeypatch):
    # proveedor sin detail(): la escalera sale del mismo resolve que ya
    # llena título y sinopsis — sin extracción extra
    reg, _ = make_reg(QualityProvider())
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=tube&ref=x").json()
    assert [q["q"] for q in card["qualities"]] == [240, 480, 720]
    assert card["qualities"][0]["label"] == "240p"


def test_detail_grafts_the_ladder_and_caches(monkeypatch):
    # el plugin pinta su ficha (sin calidades): el core injerta la escalera
    # del resolve y la guarda — dos visitas, un solo resolve
    prov = CardQualityProvider()
    reg, _ = make_reg(prov)
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert card["title"] == "La ficha del plugin"
    assert [q["q"] for q in card["qualities"]] == [240, 480, 720]
    again = c.get("/api/plugins/hub/detail?provider=carded&ref=x").json()
    assert again["qualities"] == card["qualities"]
    assert prov.resolves == 1


def test_detail_survives_a_dead_resolve(monkeypatch):
    # el resolve muere (guarda de un solo vídeo, proveedor caído…): la ficha
    # se sirve igual y simplemente no hay selector
    reg, _ = make_reg(DeadQualityProvider())
    c = client_for(reg, monkeypatch)
    r = c.get("/api/plugins/hub/detail?provider=guarded&ref=x")
    assert r.status_code == 200
    assert r.json()["title"] == "Ficha a pesar de todo"
    assert "qualities" not in r.json()


def test_detail_keeps_the_plugin_own_ladder(monkeypatch):
    # si el plugin ya trae qualities en su detail(), manda la suya: el core
    # no la toca. El resolve sí se consulta — desde 18-dic también anuncia
    # el canal (channel_ref/channel_name) y esta ficha no lo lleva: sin
    # resolver no hay puerta al canal. Una vez por ref (la caché), no por visita.
    class OwnLadder(CardQualityProvider):
        id = "own"

        async def detail(self, ref):
            return {"title": "T", "qualities": [{"q": 1080, "label": "1080p"}]}
    prov = OwnLadder()
    reg, _ = make_reg(prov)
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=own&ref=x").json()
    assert card["qualities"] == [{"q": 1080, "label": "1080p"}]
    assert prov.resolves == 1        # la escalera no se pide a voces: el canal sí
    again = c.get("/api/plugins/hub/detail?provider=own&ref=x").json()
    assert again["qualities"] == card["qualities"]
    assert prov.resolves == 1        # dos visitas, un solo resolve


def test_detail_with_all_announcements_pays_no_resolve(monkeypatch):
    # una ficha que ya anuncia escalera, canal, archivo Y DRM no paga
    # extracción: las cuatro extras del resolve están cubiertas, nada que injertar
    class FullLadder(CardQualityProvider):
        id = "full"

        async def detail(self, ref):
            return {"title": "T", "qualities": [{"q": 1080}],
                    "channel_ref": "ch:propio", "channel_name": "El suyo",
                    "file": {"container": "mp4"}, "drm": "com.widevine.alpha"}
    prov = FullLadder()
    reg, _ = make_reg(prov)
    c = client_for(reg, monkeypatch)
    card = c.get("/api/plugins/hub/detail?provider=full&ref=x").json()
    assert card["qualities"] == [{"q": 1080}]
    assert card["channel_ref"] == "ch:propio"
    assert card["file"] == {"container": "mp4"}
    assert card["drm"] == "com.widevine.alpha"
    assert prov.resolves == 0


# --- el play: la elección vuelve como ?q= ---------------------------------------

class FakeRegistry:
    def __init__(self, result):
        self.result = result

    async def resolve(self, provider, ref):
        return dict(self.result)


@pytest.fixture()
def browser():
    from vass.db import Player
    return Player(name="b", kind="browser", config_json="{}")


def _play(target, player, monkeypatch, result):
    import vass.plugins as VP
    monkeypatch.setattr(VP, "registry", FakeRegistry(result))

    async def fake_probe(url, headers):
        return {"tracks": None, "dvr": 0, "vod": True}
    monkeypatch.setattr(PB, "probe_master", fake_probe)
    return asyncio.run(PB._resolve_plugin(None, target, player))


def _token_url(r):
    return PB.plugin_relay(PB.relay_token_of(r["url"]))["url"]


def test_play_rides_the_choice_on_the_master(browser, monkeypatch):
    r = _play({"provider": "p", "ref": "r", "q": "480"}, browser, monkeypatch,
              {"url": "http://origin/master.m3u8",
               "qualities": [{"q": 240}, {"q": 480}]})
    assert _token_url(r) == "http://origin/master.m3u8?q=480"


def test_play_quality_joins_an_existing_query(browser, monkeypatch):
    r = _play({"provider": "p", "ref": "r", "q": "240"}, browser, monkeypatch,
              {"url": "http://origin/master.m3u8?tok=abc",
               "qualities": [{"q": 240}]})
    assert _token_url(r) == "http://origin/master.m3u8?tok=abc&q=240"


def test_play_never_invents_the_quality(browser, monkeypatch):
    # sin anuncio de calidades no hay ?q= que valga: el suelo del plugin manda
    r = _play({"provider": "p", "ref": "r", "q": "480"}, browser, monkeypatch,
              {"url": "http://origin/master.m3u8"})
    assert _token_url(r) == "http://origin/master.m3u8"
    # y una elección basura (no numérica, cero, vacía) tampoco viaja
    for junk in ("nope", "0", "", None):
        r = _play({"provider": "p", "ref": "r", "q": junk}, browser, monkeypatch,
                  {"url": "http://origin/master.m3u8",
                   "qualities": [{"q": 240}]})
        assert _token_url(r) == "http://origin/master.m3u8"


# --- la elección persiste por usuario como las pistas ----------------------------

@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def user(db):
    u = User(username="quality-prefs")
    db.add(u)
    db.commit()
    db.refresh(u)
    yield u
    db.exec(delete(KV).where(KV.key.startswith(f"playpref:{u.id}:")))
    db.delete(u)
    db.commit()


def test_play_prefs_roundtrip_the_quality(db, user):
    WR.put_prefs(WR.PrefIn(item_key="plugin:tube:yt:x", audio="1",
                           sub="0", q="480"), user, db)
    out = WR.get_prefs(user, db)
    assert out["plugin:tube:yt:x"] == {"audio": "1", "sub": "0", "q": "480"}
    # la siguiente elección pisa la anterior en la misma fila
    WR.put_prefs(WR.PrefIn(item_key="plugin:tube:yt:x", q="240"), user, db)
    assert WR.get_prefs(user, db)["plugin:tube:yt:x"]["q"] == "240"


def test_play_prefs_drop_a_junk_quality(db, user):
    # la q viaja como altura o no viaja: la basura no se almacena
    WR.put_prefs(WR.PrefIn(item_key="plugin:tube:yt:y", q="cualidad"), user, db)
    assert WR.get_prefs(user, db)["plugin:tube:yt:y"] == {"audio": "",
                                                          "sub": "", "q": ""}
