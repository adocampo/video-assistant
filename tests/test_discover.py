"""Descubrimiento y rename HA→VA: la config descubierta se reconstruye sola.

El caso real que trajo el fix: re-emparejar el Panel bajo el área «Despacho»
dejó servicios rancios en el player (el slug del servicio no lleva el prefijo
de área y el de las entidades sí), y el parche a mano en la BD está prohibido:
cada barrido debe reconstruir lo descubierto. Y el rename desde HA (PUT con
name+services) re-deriva la puerta esphome del slug nuevo.
"""
import json

from sqlmodel import Session

from vass import ha, hadiscover
from vass.db import Player, engine


# ---- _owns: el slug con prefijo de área -------------------------------------

def test_owns_prefijo_area_y_delimitador():
    assert hadiscover._owns("techo5_panel_9e2eea_video_state",
                            "techo5_panel_9e2eea", "_video_state")
    assert hadiscover._owns("despacho_techo5_panel_9e2eea_video_state",
                            "techo5_panel_9e2eea", "_video_state")
    assert hadiscover._owns("salon", "salon")
    assert hadiscover._owns("despacho_salon", "salon")
    assert hadiscover._owns("salon_speaker", "salon", "_speaker")
    # el delimitador importa: «panel» no es dueño de «panelera_video_state»
    assert not hadiscover._owns("panelera_video_state", "panel", "_video_state")
    assert not hadiscover._owns("misalon", "salon")
    # la regresión del susto: sin el sufijo de verdad no se recorta a ciegas
    # (select…_assistant_2 se disfrazaba de video_state con 12 caracteres)
    assert not hadiscover._owns("salon_echo_show_5_2nd_gen_assistant_2",
                                "echo_show_5_2nd_gen", "_video_state")
    assert not hadiscover._owns("despacho_radiador_on", "despacho", "_video_state")


def test_shows_prefijo_area_y_portal():
    svc = {"esphome": {"techo5_panel_9e2eea_play_video": {},
                       "despacho_play_video": {}}}
    states = [{"entity_id": "sensor.despacho_techo5_panel_9e2eea_video_state",
               "attributes": {}},
              {"entity_id": "media_player.despacho_techo5_panel_9e2eea",
               "attributes": {"friendly_name": "Panel"}}]
    out = {c["config"]["play_service"]: c["config"]
           for c in hadiscover._shows(svc, states)}
    pan = out["esphome.techo5_panel_9e2eea_play_video"]
    assert pan["state_sensor"] == "sensor.despacho_techo5_panel_9e2eea_video_state"
    assert pan["volume_entity"] == "media_player.despacho_techo5_panel_9e2eea"
    assert pan.get("portal") is True          # Portal oficial: Android
    assert "portal" not in out["esphome.despacho_play_video"]


# ---- el refresco reconstruye la config descubierta --------------------------

async def test_discover_reconstruye_config_rancia(monkeypatch):
    async def fake_states(url, token):
        return [{"entity_id": "media_player.salon",
                 "attributes": {"friendly_name": "Salón"}},
                {"entity_id": "sensor.despacho_salon_video_state",
                 "attributes": {}}]
    async def fake_services(url, token):
        return {"esphome": {"salon_play_video": {}, "salon_stop_video": {}}}
    async def empty(url, token):
        return []
    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "tok")
    monkeypatch.setattr(ha, "get_states", fake_states)
    monkeypatch.setattr(ha, "get_services", fake_services)
    monkeypatch.setattr(ha, "get_entity_registry", empty)
    monkeypatch.setattr(ha, "get_device_registry", empty)
    with Session(engine) as db:
        p = Player(name="Salón", kind="techo5", config_json=json.dumps({
            "play_service": "esphome.despacho_play_video",     # rancio
            "stop_service": "esphome.despacho_stop_video",     # rancio
            "state_sensor": "sensor.viejo_video_state",        # rancio
            "ha_name": "Salón", "vass_token": "vat_x",
        }))
        db.add(p)
        db.commit()
        try:
            await hadiscover.discover(db)
            cfg = json.loads(db.refresh(p) or p.config_json)
            assert cfg["play_service"] == "esphome.salon_play_video"
            assert cfg["stop_service"] == "esphome.salon_stop_video"
            assert cfg["state_sensor"] == "sensor.despacho_salon_video_state"
            assert cfg.get("vass_token") == "vat_x"    # lo propio se conserva
        finally:
            db.delete(p)
            db.commit()


# ---- PUT /players/{id}: rename HA→VA con servicios re-derivados -------------

def test_patch_rename_rederiva_servicios():
    from fastapi import HTTPException
    from vass.routers.playback import PlayerPatch, patch_player
    with Session(engine) as db:
        p = Player(name="Despacho", kind="techo5", config_json=json.dumps(
            {"play_service": "esphome.despacho_play_video",
             "pause_service": "esphome.despacho_pause_video",
             "ha_name": "Despacho"}))
        db.add(p)
        db.commit()
        try:
            patch_player(p.id, PlayerPatch(
                name="Salón",
                services={"play": "salon_play_video",           # pelado: se prefija
                          "pause": "",                          # retirado: fuera
                          "volume": "media_player.salon"}), None, db)
            db.refresh(p)
            cfg = json.loads(p.config_json)
            assert p.name == "Salón"
            assert cfg["ha_name"] == "Salón"        # próximo rename de HA sigue fluyendo
            assert cfg["play_service"] == "esphome.salon_play_video"
            assert "pause_service" not in cfg
            assert cfg["volume_entity"] == "media_player.salon"
            try:
                patch_player(p.id, PlayerPatch(services={"telepatia": "x"}), None, db)
                raise AssertionError("debería rechazar servicios desconocidos")
            except HTTPException as e:
                assert e.status_code == 400
        finally:
            db.delete(p)
            db.commit()
