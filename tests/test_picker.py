"""El picker táctil: la puerta es el addon_command del add-on techo5-vass.

Coordinación con el add-on (COORDINATION-picker-addon.md): las acciones
dedicadas `<slug>_show_pick`/`<slug>_set_vass_config` del diseño de core ya
no existen; todo va por `esphome.<slug>_addon_command` con args como string
JSON (un objeto da 400).
"""
import json

import pytest

from vass import ha, players as players_mod, vasspick
from vass.db import Player


def show(name="Despacho", svc="esphome.despacho_play_video"):
    return Player(name=name, kind="techo5",
                  config_json=json.dumps({"play_service": svc}))


# ---- la puerta publicada en /api/players -----------------------------------

def test_player_json_pick_door():
    out = players_mod.player_json(show())
    assert out["supports_pick"] is True
    assert out["pick_service"] == "esphome.despacho_addon_command"
    assert out["pick_addon"] == "techo5-vass"


def test_player_json_no_pick_sin_play_service():
    out = players_mod.player_json(Player(name="Navegador", kind="browser"))
    assert "pick_service" not in out
    assert not out.get("supports_pick")


# ---- show_pick: llamada y fallo tragado -------------------------------------

async def test_show_pick_llama_addon_command(monkeypatch):
    calls = []

    async def fake_call(url, token, domain, service, data=None):
        calls.append((domain, service, data))
    monkeypatch.setattr(ha, "call_service", fake_call)
    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "tok")
    assert await vasspick.show_pick(show(), "dune") is True
    domain, service, data = calls[0]
    assert (domain, service) == ("esphome", "despacho_addon_command")
    assert data["addon"] == "techo5-vass" and data["command"] == "pick"
    # args es STRING JSON: un objeto da 400 en HA
    assert isinstance(data["args"], str)
    assert json.loads(data["args"]) == {"query": "dune"}


async def test_show_pick_traga_fallo(monkeypatch):
    async def boom(*a, **k):
        raise ha.HAError("servicio no existe")
    monkeypatch.setattr(ha, "call_service", boom)
    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "tok")
    # el flujo de voz sigue leyendo la lista por altavoz: False, no excepción
    assert await vasspick.show_pick(show(), "dune") is False


async def test_show_pick_no_techo5_no_llama(monkeypatch):
    called = []

    async def spy(*a, **k):
        called.append(1)
    monkeypatch.setattr(ha, "call_service", spy)
    navegador = Player(name="Chrome", kind="browser",
                       config_json=json.dumps({"play_service": ""}))
    assert await vasspick.show_pick(navegador, "dune") is False
    assert not called


# ---- auto-provisión reorientada a set_config --------------------------------

async def test_provision_usa_addon_command(monkeypatch):
    calls = []

    async def fake_call(url, token, domain, service, data=None):
        calls.append((domain, service, data))
    monkeypatch.setattr(ha, "call_service", fake_call)
    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "tok")
    monkeypatch.setattr(vasspick.config, "PUBLIC_URL", "http://vass:8099")
    monkeypatch.setattr(vasspick, "_device_token", lambda db, p: "vat_x")
    monkeypatch.setattr(vasspick, "_mark", lambda db, p, patch: None)
    assert await vasspick.provision(None, show()) is True
    domain, service, data = calls[0]
    assert (domain, service) == ("esphome", "despacho_addon_command")
    assert data["addon"] == "techo5-vass" and data["command"] == "set_config"
    args = json.loads(data["args"])
    assert args == {"url": "http://vass:8099", "token": "vat_x",
                    "player_id": None}
