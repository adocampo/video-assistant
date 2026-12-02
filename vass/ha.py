"""Cliente mínimo de Home Assistant (websocket API).

Un PAT de HA vale para REST y websocket; aquí solo necesitamos websocket:
`auth/current_user` (identidad tras un login con PAT) y `call_service`
(controlar reproductores — TECHO5 vía ESPHome — en F2).
"""
import json

from websockets.asyncio.client import connect

from . import config


def ha_url() -> str:
    """URL de servicio de HA: manda lo guardado en Ajustes → Home Assistant;
    si está vacío, la variable de entorno VASS_HA_URL (despliegues antiguos)."""
    from . import settings as settings_mod
    return ((settings_mod.current().get("haUrl") or "").strip().rstrip("/")
            or config.HA_URL)


def ha_token() -> str:
    """PAT de servicio (el que controla reproductores, no el de login):
    manda lo guardado en Ajustes; si no, la variable VASS_HA_TOKEN."""
    from . import settings as settings_mod
    return ((settings_mod.current().get("haToken") or "").strip()
            or config.HA_TOKEN)


class HAError(Exception):
    pass


class HAAuthError(HAError):
    """El token no es válido (o HA no responde)."""


def _ws_url(http_url: str) -> str:
    return http_url.replace("http", "ws", 1) + "/api/websocket"


async def _ws_call(url: str, token: str, command: dict, timeout: float = 15):
    """Conecta, autentica y ejecuta un comando; devuelve su result."""
    # max_size=None: los registros de entidades/devices de un HA grande pasan
    # del límite por defecto (1 MB) y el frame gigante cortaba la conexión.
    async with connect(_ws_url(url), open_timeout=timeout, close_timeout=5,
                       max_size=None) as ws:
        hello = json.loads(await ws.recv())
        if hello.get("type") == "auth_required":
            await ws.send(json.dumps({"type": "auth", "access_token": token}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("type") == "auth_ok":
                    break
                if msg.get("type") == "auth_failed":
                    raise HAAuthError("token rechazado por HA")
        mid = 1
        await ws.send(json.dumps({"id": mid, **command}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") != mid:
                continue
            if msg.get("type") == "result" and msg.get("success"):
                return msg.get("result")
            err = msg.get("error") or {}
            raise HAError(err.get("message", f"error HA: {msg.get('type')}"))


async def current_user(url: str, token: str) -> dict:
    """{id, name, is_owner, is_admin, ...} del dueño del token.

    Lanza HAAuthError si el token no es válido.
    """
    return await _ws_call(url, token, {"type": "auth/current_user"})


async def call_service(url: str, token: str, domain: str, service: str,
                        data: dict | None = None):
    return await _ws_call(url, token, {
        "type": "call_service",
        "domain": domain,
        "service": service,
        "service_data": data or {},
    })


async def get_states(url: str, token: str) -> list:
    return await _ws_call(url, token, {"type": "get_states"})


async def get_services(url: str, token: str) -> dict:
    """{dominio: {servicio: {...}}} de todo lo que HA expone ahora mismo."""
    return await _ws_call(url, token, {"type": "get_services"}, timeout=30)


async def get_entity_registry(url: str, token: str) -> list:
    """Fichas del registro de entidades (entity_id → device_id, platform…)."""
    return await _ws_call(url, token, {"type": "config/entity_registry/list"},
                          timeout=30)


async def get_device_registry(url: str, token: str) -> list:
    """Fichas del registro de dispositivos (id, name, name_by_user, area…)."""
    return await _ws_call(url, token, {"type": "config/device_registry/list"},
                          timeout=30)


async def ha_alive() -> dict:
    """Estado de la conexión global VASS→HA (la del PAT de config)."""
    if not (ha_url() and ha_token()):
        return {"configured": False, "ok": False}
    try:
        me = await current_user(ha_url(), ha_token())
        cfg = await _ws_call(ha_url(), ha_token(), {"type": "get_config"})
        return {"configured": True, "ok": True, "as": me.get("name"),
                "ha_version": (cfg or {}).get("version")}
    except HAError as e:
        return {"configured": True, "ok": False, "error": str(e)}
