"""V3: webplayer availability — the §V3.5 routing table, the add-on matching,
the freshness machine and the /api/players snapshot.

Everything runs against a faked HA and a simulated provider: no network, no
devices, no commercial accounts. The decision function is exercised case by
case (the coordination doc's table); the availability summary is exercised
through the real entity naming the W lane observed
(`binary_sensor.despacho_despacho_web_player_*`), including the negatives
that matter — a foreign device, the Picker riding the same generic door, an
add-on too old to report `available`, and a stale read.
"""
import json
from datetime import timedelta

import pytest
from sqlmodel import Session, delete

from vass import config, webplayer_status as WS
from vass.db import KV, Player, engine, kv_put, utcnow


# --- helpers ------------------------------------------------------------------

def _state(entity_id: str, state: str) -> dict:
    """One HA state object, shaped like get_states returns it."""
    return {"entity_id": entity_id, "state": state, "attributes": {}}


def _web_states(available: str = "on", showing: str = "off",
                playing: str = "off") -> list:
    """The three Web Player binary sensors of the «Despacho» Show, the way
    HA really names them (device slug doubled, not the service slug)."""
    return [
        _state("binary_sensor.despacho_despacho_web_player_showing", showing),
        _state("binary_sensor.despacho_despacho_web_player_playing", playing),
        _state("binary_sensor.despacho_despacho_web_player_available",
               available),
    ]


def set_snapshot(states, services=None, age_s=0):
    """Put an HA snapshot in the cache, `age_s` seconds old."""
    WS._raw["states"] = states
    WS._raw["services"] = services or {}
    WS._raw["refreshed_at"] = utcnow() - timedelta(seconds=age_s)
    WS._raw["ha_ok"] = True
    WS._raw["error"] = ""


# --- fixtures -----------------------------------------------------------------

@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def clean_snapshot():
    """The HA snapshot cache is module-level: every test starts from an empty
    one and leaves it as it found it."""
    saved = dict(WS._raw)
    WS._raw.update(states=None, services=None, refreshed_at=None,
                   ha_ok=False, error="")
    yield
    WS._raw.clear()
    WS._raw.update(saved)


@pytest.fixture()
def show(db):
    """A TECHO5 Show that opted in to the webplayer, named like the real one."""
    p = Player(name="Altavoz Despacho", kind="techo5",
               config_json=json.dumps({
                   "play_service": "esphome.despacho_play_video",
                   "stop_service": "esphome.despacho_stop_video",
                   "webplayer": True}))
    db.add(p)
    db.commit()
    db.refresh(p)
    yield p
    row = db.get(KV, WS._EME_KEY.format(p.id))
    if row:
        db.delete(row)
    db.exec(delete(KV).where(KV.key.like("webplayer:eme:%")))
    db.delete(p)
    db.commit()


@pytest.fixture()
def wp_on(monkeypatch):
    """The global experimental flag on (conftest pins it off)."""
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)


# --- the routing table (§V3.5), row by row -----------------------------------

def test_web_convencional_keeps_its_road():
    # Row 1: the SPA plays it, exactly as before — DRM or not.
    for drm in (False, True):
        d = WS.decide("browser", is_group=False, is_drm=drm)
        assert d["route"] == WS.ROUTE_BROWSER
        assert d["commercial"] is True      # the existing flow plays Widevine
        assert d["reason"] == ""


def test_sin_drm_en_techo5_va_al_nativo():
    # Row 2: unprotected content keeps the native _launch_on_ha road.
    d = WS.decide("techo5", is_group=False, is_drm=False)
    assert d["route"] == WS.ROUTE_NATIVE
    assert d["commercial"] is False         # the native player has no CDM


def test_drm_en_techo5_habilitado_y_listo_reserva_w():
    # Row 3: reserve the Web Player and open the page — but a NEW commercial
    # emission is gated until V5, so it does not answer «yes» yet.
    d = WS.decide("techo5", is_group=False, is_drm=True,
                  webplayer={"enabled": True, "ready": True})
    assert d["route"] == WS.ROUTE_WEBPLAYER
    assert d["commercial"] is False


def test_drm_sin_complemento_o_renderer_es_error_claro():
    # Row 4: no add-on / renderer / EME → a clear error, never an FFmpeg
    # fallback (a transcode strips nothing and serves a dead stream).
    for wp in ({"enabled": True, "ready": False,
                "reason": "the renderer is not reachable"},
               {"enabled": True, "ready": False,
                "reason": "webplayer add-on not detected on this Show"},
               {"enabled": False, "ready": True},
               None):
        d = WS.decide("techo5", is_group=False, is_drm=True, webplayer=wp)
        assert d["route"] == WS.ROUTE_ERROR
        assert d["commercial"] is False


def test_drm_rechaza_el_grupo_completo_antes_de_lanzar_a_alguien():
    # Row 5: the whole group is refused before any member is launched.
    d = WS.decide("techo5", is_group=True, is_drm=True)
    assert d["route"] == WS.ROUTE_REJECT_GROUP
    assert d["commercial"] is False
    # and it wins even over a ready destination or a broken provider
    d = WS.decide("techo5", is_group=True, is_drm=True,
                  webplayer={"enabled": True, "ready": True},
                  provider_ok=False)
    assert d["route"] == WS.ROUTE_REJECT_GROUP


def test_proveedor_sin_cierre_individual_desactiva_la_ruta():
    # Row 6: a provider that cannot release individually has no commercial
    # road — even with a perfectly ready Show.
    d = WS.decide("techo5", is_group=False, is_drm=True, provider_ok=False,
                  webplayer={"enabled": True, "ready": True})
    assert d["route"] == WS.ROUTE_ERROR
    assert d["commercial"] is False
    # a provider that CAN close keeps the road open for a ready Show
    d = WS.decide("techo5", is_group=False, is_drm=True, provider_ok=True,
                  webplayer={"enabled": True, "ready": True})
    assert d["route"] == WS.ROUTE_WEBPLAYER


def test_grupo_sin_drm_no_lo_toca_esta_mesa():
    # the table only gates protected content; an unprotected group is the
    # existing fan-out's business
    d = WS.decide("techo5", is_group=True, is_drm=False)
    assert d["route"] == WS.ROUTE_NATIVE


def test_decide_no_deja_rastro():
    # the decision is pure: same inputs → same output, nothing else touched
    a = WS.decide("techo5", False, True, {"enabled": True, "ready": True})
    b = WS.decide("techo5", False, True, {"enabled": True, "ready": True})
    assert a == b


# --- the summary: matching the add-on to the Show ----------------------------

def test_resumen_solo_aplica_a_techo5(db):
    for kind in ("browser", "ha", "group"):
        s = WS.availability(db, Player(name="x", kind=kind, config_json="{}"))
        assert s["enabled"] is False
        assert s["installed"] is False
        assert "TECHO5" in s["reason"]


def test_sin_lectura_de_ha_es_desconocido(db, show):
    # states is None: HA has not been read → unknown, never a guess
    s = WS.availability(db, show)
    assert s["installed"] is False
    assert s["ready"] is False
    assert "not been read" in s["reason"]


def test_sin_play_service_no_se_puede_comandar(db):
    p = Player(name="Sin puerta", kind="techo5", config_json="{}")
    set_snapshot(_web_states())
    s = WS.availability(db, p)
    assert s["installed"] is False
    assert "play_service" in s["reason"]


def test_add_on_no_detectado(db, show):
    set_snapshot([])                       # HA up, but no webplayer sensors
    s = WS.availability(db, show)
    assert s["installed"] is False
    assert s["ready"] is False
    assert "not detected" in s["reason"]


def test_solo_los_sensores_web_player_cuentan(db, show):
    # the Picker rides the SAME generic addon_command door and another add-on
    # (browser) has its own sensors: neither is the Web Player
    set_snapshot([
        _state("binary_sensor.despacho_despacho_browser_showing", "off"),
        _state("sensor.despacho_despacho_video_state", "idle"),
    ])
    s = WS.availability(db, show)
    assert s["installed"] is False


def test_empareja_con_el_nombre_real_del_dispositivo(db, show, wp_on):
    # the device slug is doubled (despacho_despacho_), NOT the service slug
    set_snapshot(_web_states(available="off"))
    s = WS.availability(db, show)
    assert s["enabled"] is True
    assert s["installed"] is True
    assert s["checked_at"] is not None


def test_sensores_de_un_dispositivo_ajeno_no_emparejan(db):
    p = Player(name="Otro", kind="techo5",
               config_json=json.dumps(
                   {"play_service": "esphome.cocina_play_video",
                    "webplayer": True}))
    # only the Despacho sensors exist: they belong to another Show
    set_snapshot(_web_states())
    s = WS.availability(db, p)
    assert s["installed"] is False


# --- the summary: the freshness machine --------------------------------------

def test_renderer_apagado_no_esta_listo(db, show):
    set_snapshot(_web_states(available="off"))
    s = WS.availability(db, show)
    assert s["installed"] is True
    assert s["ready"] is False
    assert "renderer is not reachable" in s["reason"]


def test_lectura_caducada_es_desconocida(db, show, wp_on):
    # a read older than the TTL is unknown, even if it once said «on»
    WS.record_eme_test(db, show.id, ["com.widevine.alpha"])
    set_snapshot(_web_states(available="on"),
                 age_s=WS.SNAPSHOT_TTL_S + 5)
    s = WS.availability(db, show)
    assert s["installed"] is True          # last known, honestly reported
    assert s["ready"] is False
    assert "stale" in s["reason"] or "unreachable" in s["reason"]


def test_add_on_antiguo_sin_sensor_available(db, show):
    # 0.1.0 has showing/playing but no available: renderer unknown
    set_snapshot([
        _state("binary_sensor.despacho_despacho_web_player_showing", "off"),
        _state("binary_sensor.despacho_despacho_web_player_playing", "off"),
    ])
    s = WS.availability(db, show)
    assert s["installed"] is True
    assert s["ready"] is False
    assert "0.2.0" in s["reason"]


def test_sensor_available_unavailable_es_desconocido(db, show):
    set_snapshot(_web_states(available="unavailable"))
    s = WS.availability(db, show)
    assert s["installed"] is True
    assert s["ready"] is False
    assert "unknown" in s["reason"]


# --- the summary: the EME proof (signal 3) -----------------------------------

def test_renderer_arriba_sin_prueba_eme_no_está_listo(db, show):
    set_snapshot(_web_states(available="on"))
    s = WS.availability(db, show)
    assert s["installed"] is True
    assert s["ready"] is False
    assert s["key_systems"] == []
    assert "EME" in s["reason"]


def test_prueba_eme_valida_hace_apto_y_anuncia_el_sistema(db, show, wp_on):
    set_snapshot(_web_states(available="on"))
    WS.record_eme_test(db, show.id, ["com.widevine.alpha"])
    s = WS.availability(db, show)
    assert s["ready"] is True
    assert s["key_systems"] == ["com.widevine.alpha"]
    assert s["reason"] == ""


def test_solo_se_anuncia_lo_que_paso_la_prueba(db, show):
    # a recorded test that named no key system announces nothing
    set_snapshot(_web_states(available="on"))
    kv_put(db, WS._EME_KEY.format(show.id),
           json.dumps({"key_systems": [], "checked_at": utcnow().isoformat()}))
    s = WS.availability(db, show)
    assert s["ready"] is False
    assert s["key_systems"] == []


def test_prueba_eme_caducada_es_desconocida(db, show):
    set_snapshot(_web_states(available="on"))
    old = (utcnow() - timedelta(seconds=WS.EME_MAX_AGE_S + 1)).isoformat()
    kv_put(db, WS._EME_KEY.format(show.id),
           json.dumps({"key_systems": ["com.widevine.alpha"],
                       "checked_at": old}))
    s = WS.availability(db, show)
    assert s["ready"] is False
    assert "too old" in s["reason"]


# --- the snapshot: one read for the whole list (§V3.3) -----------------------

async def test_ensure_fresh_hace_una_sola_lectura(monkeypatch):
    reads = {"states": 0, "services": 0}

    async def fake_states(url, token):
        reads["states"] += 1
        return _web_states()

    async def fake_services(url, token):
        reads["services"] += 1
        return {"esphome": {"despacho_addon_command": {}}}

    monkeypatch.setattr(WS.ha, "get_states", fake_states)
    monkeypatch.setattr(WS.ha, "get_services", fake_services)
    monkeypatch.setattr(WS.ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(WS.ha, "ha_token", lambda: "tok")

    await WS.ensure_fresh()
    assert reads["states"] == 1 and reads["services"] == 1
    assert WS._raw["ha_ok"] is True
    # a second call inside the TTL does not read HA again
    await WS.ensure_fresh()
    assert reads["states"] == 1 and reads["services"] == 1


async def test_ensure_fresh_nunca_lanza_si_ha_caigue(monkeypatch):
    async def boom(url, token):
        raise WS.ha.HAError("connection refused")

    monkeypatch.setattr(WS.ha, "get_states", boom)
    monkeypatch.setattr(WS.ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(WS.ha, "ha_token", lambda: "tok")
    await WS.ensure_fresh()                 # must not raise
    assert WS._raw["ha_ok"] is False
    # and the page still answers: availability reports the staleness
    assert WS._raw["states"] is None


async def test_ensure_fresh_sin_ha_configurado_no_toca_nada(monkeypatch):
    monkeypatch.setattr(WS.ha, "ha_url", lambda: "")
    monkeypatch.setattr(WS.ha, "ha_token", lambda: "")
    called = []

    async def spy(url, token):
        called.append(url)

    monkeypatch.setattr(WS.ha, "get_states", spy)
    await WS.ensure_fresh()
    assert called == []


# --- player_json carries the summary (§V3.2) ---------------------------------

def test_player_json_techo5_lleva_el_resumen(db, show, wp_on):
    from vass import players as players_mod
    set_snapshot(_web_states(available="on"))
    WS.record_eme_test(db, show.id, ["com.widevine.alpha"])
    out = players_mod.player_json(show,
                                  webplayer=WS.availability(db, show))
    assert out["webplayer"]["ready"] is True
    assert out["webplayer"]["key_systems"] == ["com.widevine.alpha"]
    assert out["webplayer"]["enabled"] is True


def test_player_json_sin_instantanea_cae_al_resumen_basico(db):
    from vass import players as players_mod
    p = Player(name="Show sin leer", kind="techo5",
               config_json=json.dumps(
                   {"play_service": "esphome.despacho_play_video",
                    "webplayer": True}))
    out = players_mod.player_json(p)          # no snapshot handed in
    assert "webplayer" in out
    assert out["webplayer"]["installed"] is False
    assert out["webplayer"]["ready"] is False


def test_player_json_fuera_de_techo5_no_lleva_webplayer():
    from vass import players as players_mod
    out = players_mod.player_json(
        Player(name="Web", kind="browser", config_json="{}"))
    assert "webplayer" not in out


# --- the endpoint: one snapshot for the whole list (§V3.3) -------------------

def test_api_players_anade_el_resumen_a_cada_fila(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from vass.auth import require_user
    from vass.routers import playback as RP

    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    set_snapshot(_web_states(available="on"))
    with Session(engine) as s:
        p = Player(name="Endpoint Show", kind="techo5",
                   config_json=json.dumps(
                       {"play_service": "esphome.despacho_play_video",
                        "webplayer": True}))
        b = Player(name="Endpoint Web", kind="browser", config_json="{}")
        s.add(p); s.add(b); s.commit(); s.refresh(p); s.refresh(b)
        ids = [p.id, b.id]

    app = FastAPI()
    app.include_router(RP.api)
    app.dependency_overrides[require_user] = lambda: None
    client = TestClient(app)
    try:
        r = client.get("/api/players")
        assert r.status_code == 200
        rows = {row["name"]: row for row in r.json()}
        assert rows["Endpoint Show"]["webplayer"]["installed"] is True
        assert "webplayer" not in rows["Endpoint Web"]
    finally:
        with Session(engine) as s:
            for i in ids:
                pl = s.get(Player, i)
                if pl:
                    s.delete(pl)
            s.commit()
