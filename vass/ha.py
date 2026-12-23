"""Minimal Home Assistant client (websocket API).

A HA PAT works for REST and websocket; here we only need websocket:
`auth/current_user` (identity after a PAT login) and `call_service`
(controlling players — TECHO5 via ESPHome — in F2).
"""
import json

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from . import config


def ha_url() -> str:
    """HA service URL: whatever is saved in Settings → Home Assistant wins;
    if empty, the VASS_HA_URL environment variable (old deployments)."""
    from . import settings as settings_mod
    return ((settings_mod.current().get("haUrl") or "").strip().rstrip("/")
            or config.HA_URL)


def ha_token() -> str:
    """Service PAT (the one that controls players, not the login one):
    whatever is saved in Settings wins; otherwise the VASS_HA_TOKEN variable."""
    from . import settings as settings_mod
    return ((settings_mod.current().get("haToken") or "").strip()
            or config.HA_TOKEN)


class HAError(Exception):
    pass


class HAAuthError(HAError):
    """The token is not valid (or HA is not responding)."""


def _ws_url(http_url: str) -> str:
    return http_url.replace("http", "ws", 1) + "/api/websocket"


async def _ws_call(url: str, token: str, command: dict, timeout: float = 15):
    """Connects, authenticates and runs a command; returns its result.

    Network failures (HA restarting, wrong URL) come out as HAError too: it
    is the only thing the callers catch."""
    try:
        return await _ws_exchange(url, token, command, timeout)
    except (OSError, TimeoutError, WebSocketException) as e:
        raise HAError(f"HA unreachable: {e or type(e).__name__}") from e


async def _ws_exchange(url: str, token: str, command: dict, timeout: float):
    # max_size=None: entity/device records on a large HA exceed the default
    # limit (1 MB) and the giant frame was cutting the connection.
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
                    raise HAAuthError("token rejected by HA")
        mid = 1
        await ws.send(json.dumps({"id": mid, **command}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") != mid:
                continue
            if msg.get("type") == "result" and msg.get("success"):
                return msg.get("result")
            err = msg.get("error") or {}
            raise HAError(err.get("message", f"HA error: {msg.get('type')}"))


async def current_user(url: str, token: str) -> dict:
    """{id, name, is_owner, is_admin, ...} of the token's owner.

    Raises HAAuthError if the token is not valid.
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
    """{domain: {service: {...}}} of everything HA exposes right now."""
    return await _ws_call(url, token, {"type": "get_services"}, timeout=30)


async def get_entity_registry(url: str, token: str) -> list:
    """Entity registry entries (entity_id → device_id, platform…)."""
    return await _ws_call(url, token, {"type": "config/entity_registry/list"},
                          timeout=30)


async def get_device_registry(url: str, token: str) -> list:
    """Device registry entries (id, name, name_by_user, area…)."""
    return await _ws_call(url, token, {"type": "config/device_registry/list"},
                          timeout=30)


async def ha_alive() -> dict:
    """State of the global VASS→HA connection (the one from the config PAT)."""
    if not (ha_url() and ha_token()):
        return {"configured": False, "ok": False}
    try:
        me = await current_user(ha_url(), ha_token())
        cfg = await _ws_call(ha_url(), ha_token(), {"type": "get_config"})
        return {"configured": True, "ok": True, "as": me.get("name"),
                "ha_version": (cfg or {}).get("version")}
    except HAError as e:
        return {"configured": True, "ok": False, "error": str(e)}
