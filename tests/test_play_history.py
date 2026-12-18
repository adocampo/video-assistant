"""La tabla «Reproducciones recientes» dice la verdad (owner, 18-dic).

Dos mentiras que vivían en la lista: la columna «Vía» decía «directo» para
todo (era el flag del proxy, no la fuente) y «Estado» se fiaba del último
estado guardado — un Panel parado hace horas seguía luciendo «Reproduciendo».
El arreglo: el core REGISTRA la fuente al lanzar (plex, dispatcharr, local,
el nombre del plugin) y, al leer la lista, las filas que aún figuran de
reproduciendo se contrastan con el estado real de HA; si el aparato no
responde, «desconocido» — la lista no avala lo que no puede ver. Y la ficha
de plugin hereda del resolve el canal del vídeo (`channel_ref` +
`channel_name`) para que el nombre del canal sea una puerta. Todo con HA y
registry falsos, sin red ni aparatos."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, delete

from vass import playback as PB
from vass import plugins as P
from vass.auth import require_user
from vass.db import PlaybackSession, Player, engine
from vass.routers import playback as RR


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def track(db):
    made = []

    def add(obj):
        db.add(obj)
        db.commit()
        db.refresh(obj)
        made.append(obj)
        return obj
    yield add
    for o in reversed(made):
        db.delete(o)
    db.commit()


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(RR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


def fake_live(states):
    """now_playing falso: player_id → estado del sensor HA."""
    async def now_playing(db):
        return [{"id": pid, "state": st} for pid, st in states.items()]
    return now_playing


# ── la fuente que el core registra al lanzar ──────────────────────────────────

def test_source_label_native_kinds():
    assert PB.source_label({"kind": "plex"}) == "plex"
    assert PB.source_label({"kind": "file"}) == "local"
    assert PB.source_label({"kind": "darr"}) == "dispatcharr"
    assert PB.source_label({"kind": "darrvod"}) == "dispatcharr"
    assert PB.source_label({}) == ""
    assert PB.source_label(None) == ""


def test_source_label_plugin_names_its_plugin(monkeypatch):
    # «plugin» no le dice nada al usuario: manda el nombre del manifiesto
    reg = P.Registry()
    info = P.PluginInfo(id="hub", manifest={"name": "RTVE Play"})
    reg.plugins["hub"] = info

    class Prov:
        id = "tve_live"

        async def search(self, q, l):
            return []

        async def resolve(self, ref):
            return {"url": "http://x"}
    reg.add_provider("hub", Prov(), 1.0)
    monkeypatch.setattr(P, "registry", reg)
    assert PB.source_label({"kind": "plugin", "provider": "tve_live"}) == "RTVE Play"
    # un proveedor que ya no está en el registry: el id mejor que nada
    assert PB.source_label({"kind": "plugin", "provider": "fantasma"}) == "fantasma"
    assert PB.source_label({"kind": "plugin"}) == "plugin"


# ── el historial: estado real, fuente y puerta de parada ──────────────────────

def _rows(client):
    return client.get("/api/play/history").json()


def test_history_asks_ha_before_claiming_playing(db, track, client, monkeypatch):
    p = track(Player(name="Panel", kind="ha", config_json="{}"))
    q = track(Player(name="Despacho", kind="ha", config_json="{}"))
    track(PlaybackSession(user_id=1, player_id=p.id, item_ref="plex:{}",
                          title="Mentira vieja", state="playing", source="plex"))
    track(PlaybackSession(user_id=1, player_id=q.id, item_ref="plex:{}",
                          title="Ya parada", state="stopped", source="plex"))
    # el Panel dice la verdad (sigue); Despacho ya no está en HA en absoluto
    monkeypatch.setattr(PB, "now_playing", fake_live({p.id: "playing"}))
    by_title = {r["title"]: r for r in _rows(client)}
    assert by_title["Mentira vieja"]["state"] == "playing"
    assert by_title["Mentira vieja"]["stored_state"] == "playing"
    assert by_title["Mentira vieja"]["source"] == "plex"
    assert by_title["Mentira vieja"]["player_id"] == p.id
    # una fila terminada no se consulta: su estado lo escribió el core
    assert by_title["Ya parada"]["state"] == "stopped"
    assert by_title["Ya parada"]["stored_state"] == "stopped"


def test_history_maps_the_live_states(db, track, client, monkeypatch):
    p = track(Player(name="Panel", kind="ha", config_json="{}"))
    track(PlaybackSession(user_id=1, player_id=p.id, item_ref="x:{}",
                          title="Viva", state="playing"))
    for sensor, claimed in [("playing", "playing"), ("buffering", "playing"),
                            ("loading", "playing"), ("paused", "paused"),
                            ("idle", "stopped"), ("off", "stopped"),
                            ("unavailable", "desconocido"), ("", "desconocido")]:
        monkeypatch.setattr(PB, "now_playing", fake_live({p.id: sensor}))
        assert _rows(client)[0]["state"] == claimed, sensor


def test_history_without_ha_is_honest(db, track, client, monkeypatch):
    # HA no contesta a nadie: nada puede afirmar «Reproduciendo»
    p = track(Player(name="Panel", kind="ha", config_json="{}"))
    track(PlaybackSession(user_id=1, player_id=p.id, item_ref="x:{}",
                          title="¿Viva?", state="playing"))
    monkeypatch.setattr(PB, "now_playing", fake_live({}))
    assert _rows(client)[0]["state"] == "desconocido"


def test_history_derives_the_source_of_old_rows(db, track, client, monkeypatch):
    # filas anteriores a la columna: la fuente se saca del target guardado
    p = track(Player(name="b", kind="browser", config_json="{}"))
    track(PlaybackSession(user_id=1, player_id=p.id, source="",
                          item_ref="darr:{'kind': 'darr', 'id': 1}",
                          title="Vieja", state="stopped"))
    track(PlaybackSession(user_id=1, player_id=p.id, source="",
                          item_ref="plugin:{'kind': 'plugin', 'provider': 'youtube'}",
                          title="Vieja de plugin", state="stopped"))
    monkeypatch.setattr(PB, "now_playing", fake_live({}))
    by_title = {r["title"]: r for r in _rows(client)}
    assert by_title["Vieja"]["source"] == "dispatcharr"
    assert by_title["Vieja de plugin"]["source"] == "youtube"
