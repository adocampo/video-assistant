"""Sistema de plugins de Video Assistant (in-process, con guardas).

Un plugin es un módulo/paquete con una función `register(api)` que se descubre
por entry-point (grupo `vass.plugins`) o por fichero .py en VASS_PLUGINS_DIR. El
plugin solo conoce el `api` (PluginApi) que se le pasa: por ahí registra todo
(proveedores de contenido, routers FastAPI, hooks de arranque/paro).

El core NUNCA llama al código de un plugin a pelo: cada llamada pasa por el
dispatcher, que garantiza que un plugin roto añade cero funcionalidad pero
también cero disfunción:

  - import/register fallidos  → plugin en FAILED, el core arranca igual;
  - cada llamada va envuelta en try/except + asyncio.wait_for (timeout);
  - N fallos consecutivos     → circuit breaker: el plugin pasa a FAILED y
    se salta (con reintentos half-open en frío) hasta reiniciar o reactivarlo
    a mano desde /api/plugins;
  - la búsqueda es fan-out: un proveedor que revienta solo aporta 0 resultados.

Convenciones de datos (JSON-affinity, el core no las interpreta más allá):
  item    = {"ref": str, "title": str, "poster": str|None, ...}  — `ref` es
            opaco para el core: lo produce y lo consume el propio plugin.
  resolve = {"url": str, "headers": {..}?} — lo que necesita un reproductor.
"""
from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.util
import inspect
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from fastapi import APIRouter, FastAPI

from . import config as vass_config
from .db import KV, engine

log = logging.getLogger("vass.plugins")

ENTRY_GROUP = "vass.plugins"
CALL_TIMEOUT = 15.0        # s por llamada a proveedor (search/resolve)
DETAIL_TIMEOUT = 30.0      # s para detail(): puede paginar catálogos enteros
                           # (un programa de RNE con 2400 episodios tarda ~10)
HOOK_TIMEOUT = 30.0        # s por hook de arranque/paro
FAIL_THRESHOLD = 5         # fallos consecutivos antes de desactivar
COOLDOWN = 60.0            # s hasta el siguiente intento half-open
CONFIG_PREFIX = "plugin."  # clave KV del config de cada plugin
PROVIDERS_OFF_KEY = "plugin.providers_off"  # KV: proveedores apagados a mano


class State(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"   # vive, pero algún hook falló
    FAILED = "failed"       # circuit breaker o fallo de carga
    DISABLED = "disabled"   # apagado a mano


class Provider(Protocol):
    """Proveedor de contenido (lo que será YouTube: buscar y resolver).

    Opcionalmente puede exponer:
      * `browse(query: str|None, limit, offset=0) -> list[item]`: si lo hace,
        aparece como una fuente navegable más en /api/browse (la rejilla de
        Browse trata igual lo nativo y lo aportado por plugins). El `offset`
        es opcional: quien no lo declare sigue valiendo, pero su primera
        página es la única que se puede pedir (la SPA no le ofrece «cargar
        más»). Quien lo declare debe devolver el corte [offset, offset+limit)
        de su catálogo, en un orden estable entre llamadas.
      * `detail(ref) -> dict`: ficha completa de un item (sinopsis, cast,
        pistas de audio/subtítulos…). La SPA abre ficha en vez de reproducir
        a ciegas cuando el proveedor la tiene.
    Y puede declarar `media` ('movie' | 'show' | 'tv') para que la SPA sepa
    en qué filtro ofrecerlo sin adivinar."""

    id: str
    title: str

    async def search(self, query: str, limit: int) -> list[dict]: ...

    async def resolve(self, ref: str) -> dict: ...


@dataclass
class _Reg:
    """Lo que un plugin registró (todo con el id del plugin pegado)."""
    providers: dict[str, tuple[Provider, float]] = field(default_factory=dict)
    routers: list[APIRouter] = field(default_factory=list)
    startup: list = field(default_factory=list)
    shutdown: list = field(default_factory=list)


@dataclass
class PluginInfo:
    id: str
    version: str = ""
    state: State = State.OK
    error: str = ""            # último error visible (carga o circuit breaker)
    fails: int = 0             # fallos consecutivos (circuit breaker)
    last_error: str = ""       # último error en llamadas
    last_fail_ts: float = 0.0
    half_open: bool = False    # True mientras se prueba tras el cooldown
    manifest: dict = field(default_factory=dict)
    reg: _Reg = field(default_factory=_Reg)

    def public(self) -> dict:
        return {
            "id": self.id, "version": self.version, "state": self.state.value,
            "error": self.error or self.last_error, "fails": self.fails,
            "providers": sorted(self.reg.providers),
            "name": self.manifest.get("name", self.id),
            "description": self.manifest.get("description", ""),
            "provides": self.manifest.get("provides", []),
            "stage": self.manifest.get("stage", "stable"),
            "documentation": self.manifest.get("documentation", ""),
            # schema de configuración que la SPA pinta como formulario genérico
            # ([{key, type, label, required, help}]); el plugin lo declara en su
            # manifest y lo lee por api.config()
            "config_schema": self.manifest.get("config", []),
            # prefijo del router propio del plugin (/api/x-tve…): la SPA lo usa
            # para la convención de login <router>/login + <router>/status
            "router": next((r.prefix for r in self.reg.routers if r.prefix), ""),
        }


def _accepts_offset(fn) -> bool:
    """¿El browse() del proveedor acepta un tercer argumento (offset)? Los
    plugins viejos —browse(query, limit)— siguen valiendo: simplemente no
    pagina y la SPA no les ofrece «cargar más». El contrato nuevo es
    browse(query, limit, offset=0): tercer posicional, con o sin defecto."""
    if not callable(fn):
        return False
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    return any(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
               for p in params[2:])


def _providers_off() -> set[str]:
    """Proveedores apagados a mano desde la pantalla de fuentes. La lectura es
    a prueba de todo: sin BD disponible (tests fríos) se hace como que no hay
    ninguno apagado, que es el estado por defecto."""
    try:
        from sqlmodel import Session
        with Session(engine) as db:
            r = db.get(KV, PROVIDERS_OFF_KEY)
        return set(json.loads(r.value)) if r else set()
    except Exception:
        return set()


def _record(info: PluginInfo, exc: BaseException) -> None:
    info.fails += 1
    info.last_error = f"{type(exc).__name__}: {exc}"
    info.last_fail_ts = time.monotonic()
    if info.fails >= FAIL_THRESHOLD and info.state in (State.OK, State.DEGRADED):
        info.state = State.FAILED
        info.error = (f"desactivado tras {info.fails} fallos "
                      f"(último: {info.last_error})")
        log.warning("plugin %s: circuit breaker → %s", info.id, info.error)


async def _run(fn, *args, timeout: float, **kwargs):
    """Llama a fn (sync o async) con timeout; las cancelaciones pasan."""
    r = fn(*args, **kwargs)
    if inspect.isawaitable(r):
        return await asyncio.wait_for(r, timeout)
    return r


def _read_manifest(module) -> dict:
    """manifest.json al estilo Music Assistant: metadatos de cara a la UI.

    Paquetes: manifest.json dentro del paquete. Drop-in de un fichero:
    <stem>.manifest.json a su lado. Campos: name, description, version,
    provides, stage, documentation. Un manifest inválido no tumba al plugin:
    se ignora con un aviso.
    """
    try:
        f = Path(module.__file__).with_name("manifest.json")
        if not f.is_file():
            f = Path(module.__file__).with_suffix(".manifest.json")
        if not f.is_file():
            return {}
        data = json.loads(f.read_text())
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001 — metadatos bonitos, no críticos
        log.warning("plugin %s: manifest.json inválido: %s",
                    getattr(module, "__name__", "?"), e)
        return {}


class Registry:
    """Registro vivo de plugins + dispatcher con todas las guardas."""

    def __init__(self) -> None:
        self.plugins: dict[str, PluginInfo] = {}
        self._app: FastAPI | None = None

    # ---- carga -------------------------------------------------------

    async def load(self, app: FastAPI | None) -> None:
        """Descubre y registra plugins. Un plugin roto jamás impide arrancar."""
        self._app = app
        for pid, loader, version in self._discover():
            await self._load_one(pid, loader, version)

    async def _load_one(self, pid: str, loader, version: str) -> PluginInfo:
        try:
            self.plugins[pid] = PluginInfo(id=pid)
            module = loader()
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError("el módulo no expone register(api)")
            api = PluginApi(pid, self)
            await _run(register, api, timeout=HOOK_TIMEOUT)
            info = self.plugins[pid]
            info.manifest = _read_manifest(module)
            info.version = (info.manifest.get("version") or version
                            or str(getattr(module, "__version__", "")))
            domain = info.manifest.get("domain")
            if domain and domain != pid:
                log.warning("plugin %s: el domain del manifest (%s) no coincide",
                            pid, domain)
            log.info("plugin %s v%s cargado (%d proveedores)", pid,
                     info.version or "?", len(info.reg.providers))
            return info
        except Exception as e:  # noqa: BLE001 — aislar es el trabajo
            log.exception("plugin %s: fallo al cargar", pid)
            info = PluginInfo(id=pid, state=State.FAILED, version=version,
                              error=f"no cargó: {type(e).__name__}: {e}")
            self.plugins[pid] = info
            return info

    async def rescan(self) -> list[str]:
        """Carga entry-points recién instalados (pip install en caliente)."""
        import importlib
        importlib.invalidate_caches()
        nuevos = []
        for pid, loader, version in self._discover():
            if pid in self.plugins:
                continue
            await self._load_one(pid, loader, version)
            info = self.plugins[pid]
            if info.state is State.OK:
                for fn in info.reg.startup:
                    try:
                        await _run(fn, timeout=HOOK_TIMEOUT)
                    except Exception:  # noqa: BLE001
                        info.state = State.DEGRADED
            nuevos.append(pid)
        return nuevos

    async def drop(self, pid: str) -> None:
        """Descarga un plugin en caliente (antes de pip uninstall)."""
        info = self.plugins.pop(pid, None)
        if not info:
            return
        for fn in info.reg.shutdown:
            try:
                await _run(fn, timeout=HOOK_TIMEOUT)
            except Exception:  # noqa: BLE001
                log.exception("plugin %s: hook de paro en drop", pid)

    def _discover(self) -> list[tuple[str, Any, str]]:
        """(id, callable-carga, versión) desde entry-points y ficheros sueltos."""
        found: list[tuple[str, Any, str]] = []
        for ep in importlib.metadata.entry_points(group=ENTRY_GROUP):
            found.append((ep.name, ep.load, ""))
        plug_dir = Path(vass_config.DATA_DIR) / "plugins"
        if plug_dir.is_dir():
            for f in sorted(plug_dir.glob("*.py")):
                if f.stem in {pid for pid, _, _ in found}:
                    log.warning("plugin %s: el .py en disco ignora al ya cargado", f.stem)
                    continue

                def loader(f=f):
                    spec = importlib.util.spec_from_file_location(
                        f"vass_plugin_{f.stem}", f)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = mod  # dataclasses/pickle lo piden
                    spec.loader.exec_module(mod)
                    return mod

                found.append((f.stem, loader, ""))
        return found

    # ---- registro (lo que hace PluginApi) -----------------------------

    def add_provider(self, pid: str, provider: Provider, timeout: float) -> None:
        info = self.plugins[pid]
        if not getattr(provider, "id", ""):
            raise ValueError("el proveedor necesita un `id`")
        if provider.id in self._provider_owner():
            raise ValueError(f"proveedor duplicado: {provider.id}")
        info.reg.providers[provider.id] = (provider, timeout)

    def add_router(self, pid: str, router: APIRouter) -> None:
        if self._app is None:
            raise RuntimeError("routers solo se registran durante load()")
        # los plugins cargan en el lifespan, cuando el catch-all de la SPA ya
        # está registrado; si no los insertáramos antes, la SPA se comería
        # cualquier ruta de plugin (Starlette coincide en orden de registro).
        routes = self._app.router.routes
        before = len(routes)
        self._app.include_router(router)
        new = routes[before:]
        del routes[before:]
        slot = getattr(self._app.state, "plugin_slot", len(routes))
        routes[slot:slot] = new
        self.plugins[pid].reg.routers.append(router)

    def add_hook(self, pid: str, kind: str, fn) -> None:
        if not callable(fn):
            raise ValueError("el hook tiene que ser callable")
        getattr(self.plugins[pid].reg, kind).append(fn)

    def _provider_owner(self) -> dict[str, str]:
        return {p.id: info.id for info in self.plugins.values()
                for p, _ in info.reg.providers.values()}

    def owner_of(self, provider_id: str) -> str | None:
        return self._provider_owner().get(provider_id)

    # ---- ciclo de vida -------------------------------------------------

    async def startup(self) -> None:
        for info in self.plugins.values():
            if info.state in (State.FAILED, State.DISABLED):
                continue
            for fn in info.reg.startup:
                try:
                    await _run(fn, timeout=HOOK_TIMEOUT)
                except Exception as e:  # noqa: BLE001
                    info.state = State.DEGRADED
                    log.exception("plugin %s: hook de arranque falló", info.id)
                    info.last_error = f"startup: {type(e).__name__}: {e}"

    async def shutdown(self) -> None:
        for info in self.plugins.values():
            for fn in info.reg.shutdown:
                try:
                    await _run(fn, timeout=HOOK_TIMEOUT)
                except Exception:  # noqa: BLE001
                    log.exception("plugin %s: hook de paro falló", info.id)

    # ---- dispatcher con circuit breaker ---------------------------------

    def _usable(self, info: PluginInfo) -> bool:
        """¿Se le puede llamar? El FAILED tiene reintentos half-open."""
        if info.state is State.DISABLED:
            return False
        if info.state is State.FAILED:
            if time.monotonic() - info.last_fail_ts < COOLDOWN:
                return False
            info.half_open = True  # un intento en frío; si falla, vuelve a FAILED
        return True

    async def call(self, info: PluginInfo, coro, fallback: Any = None,
                   timeout: float = CALL_TIMEOUT):
        if not self._usable(info):
            coro.close()  # si no le llamamos, no le dejamos sin esperar
            return fallback
        try:
            r = await asyncio.wait_for(coro, timeout)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            if info.half_open:
                info.state, info.half_open = State.FAILED, False
            else:
                _record(info, e)
            log.warning("plugin %s: %s", info.id, f"{type(e).__name__}: {e}")
            return fallback
        if info.half_open:  # el intento en frío funcionó: de vuelta al servicio
            info.state, info.half_open, info.fails, info.error = \
                State.OK, False, 0, ""
            log.info("plugin %s: recuperado", info.id)
        elif info.fails:
            info.fails = 0
        return r

    # ---- API de alto nivel para el core ---------------------------------

    async def search_all(self, query: str, limit: int = 20) -> list[dict]:
        """Fan-out a todos los proveedores; los que revientan aportan nada.
        Cada grupo lleva provider, plugin_id y detail (si el proveedor tiene
        ficha) para que la SPA sepa si abre ficha o reproduce directo."""
        tasks, meta = [], []
        off = _providers_off()
        for info in self.plugins.values():
            for prov, timeout in info.reg.providers.values():
                if prov.id in off:
                    continue
                tasks.append(self._search_one(info, prov, query, limit, timeout))
                meta.append({"provider": prov.id, "plugin_id": info.id,
                             "detail": callable(getattr(prov, "detail", None))})
        results = await asyncio.gather(*tasks)
        return [{**m, **r} for m, r in zip(meta, results)]

    async def _search_one(self, info: PluginInfo, prov: Provider,
                          query: str, limit: int, timeout: float) -> dict:
        async def go():
            return await prov.search(query, limit)

        r = await self.call(info, go(), fallback=None, timeout=timeout)
        if r is None:
            why = info.last_error or "no disponible"
            return {"title": prov.title, "items": [], "error": why}
        return {"title": prov.title, "items": r or []}

    async def resolve(self, provider_id: str, ref: str) -> dict:
        if provider_id in _providers_off():
            raise LookupError(f"el proveedor {provider_id} está apagado")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, _ = entry

            async def go(prov=prov):
                return await prov.resolve(ref)

            r = await self.call(info, go())
            if r is None:
                raise LookupError(f"proveedor {provider_id} no disponible")
            return r
        raise LookupError(f"proveedor desconocido: {provider_id}")

    async def detail(self, provider_id: str, ref: str) -> dict:
        """Ficha de un item (metadatos + pistas), si el proveedor la tiene."""
        if provider_id in _providers_off():
            raise LookupError(f"el proveedor {provider_id} está apagado")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "detail", None)
            if not callable(fn):
                raise LookupError(f"el proveedor {provider_id} no tiene ficha")

            async def go():
                return await fn(ref)

            # el detail puede paginar catálogos enteros: holgura propia
            r = await self.call(info, go(), fallback=None,
                                timeout=max(timeout, DETAIL_TIMEOUT))
            if r is None:
                raise LookupError(f"proveedor {provider_id} no disponible")
            return r
        raise LookupError(f"proveedor desconocido: {provider_id}")

    # ---- navegación (fuente navegable para Browse) ------------------------

    def browsable(self) -> list[dict]:
        """Fuentes de plugin navegables: [{id, title, plugin, plugin_id,
        media, detail}]. `media` ('movie' | 'show' | 'tv' | '') dice qué tipo
        de contenido es lo suyo (la SPA lo ofrece en el filtro que toca);
        `detail` dice si el proveedor tiene ficha (la SPA abre ficha en vez de
        reproducir a ciegas). Los muertos y apagados no cuentan."""
        out = []
        off = _providers_off()
        for info in self.plugins.values():
            if info.state in (State.DISABLED, State.FAILED):
                continue
            for prov, _ in info.reg.providers.values():
                if prov.id in off:
                    continue
                if callable(getattr(prov, "browse", None)):
                    out.append({
                        "id": prov.id,
                        "title": getattr(prov, "title", prov.id),
                        "plugin": info.manifest.get("name", info.id),
                        "plugin_id": info.id,
                        "media": str(getattr(prov, "media", "") or ""),
                        "detail": callable(getattr(prov, "detail", None)),
                    })
        return out

    def browse_pages(self, provider_id: str) -> bool:
        """¿El proveedor acepta offset en browse()? La SPA solo ofrece
        «cargar más» si sí: los plugins viejos (browse(query, limit)) siguen
        funcionando, pero su primera página es la única que hay."""
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if entry:
                return _accepts_offset(getattr(entry[0], "browse", None))
        return False

    async def browse(self, provider_id: str, query: str | None,
                     limit: int, offset: int = 0) -> list[dict]:
        if provider_id in _providers_off():
            raise LookupError(f"el proveedor {provider_id} está apagado")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "browse", None)
            if not callable(fn):
                raise LookupError(f"el proveedor {provider_id} no se puede navegar")
            paged = _accepts_offset(fn)
            if offset > 0 and not paged:
                # el proveedor no pagina: más allá de la primera página no hay
                # nada que darle (mejor vacío que repetirle la misma página)
                return []

            async def go():
                return await fn(query, limit, offset) if paged else await fn(query, limit)

            r = await self.call(info, go(), fallback=None, timeout=timeout)
            if r is None:
                raise LookupError(f"proveedor {provider_id} no disponible")
            return r or []
        raise LookupError(f"proveedor desconocido: {provider_id}")

    # ---- estado / control manual ----------------------------------------

    def status(self) -> list[dict]:
        off = _providers_off()
        out = []
        for i in sorted(self.plugins.values(), key=lambda i: i.id):
            d = i.public()
            d["providers_detail"] = [{
                "id": p.id, "title": getattr(p, "title", p.id),
                "media": str(getattr(p, "media", "") or ""),
                "browsable": callable(getattr(p, "browse", None)),
                "detail": callable(getattr(p, "detail", None)),
                "enabled": p.id not in off,
            } for p, _ in i.reg.providers.values()]
            out.append(d)
        return out

    # ---- interruptor por proveedor --------------------------------------
    # El plugin se apaga entero con set_enabled; aquí se afina: cada proveedor
    # puede quedarse apagado (no sale en Browse/Búsqueda/TV ni resuelve). Es
    # preferencia del usuario, no del plugin: vive en el KV del core.

    def set_provider_enabled(self, provider_id: str, enabled: bool) -> dict:
        from sqlmodel import Session
        if not self._provider_owner().get(provider_id):
            raise KeyError(provider_id)
        off = _providers_off()
        if enabled:
            off.discard(provider_id)
        else:
            off.add(provider_id)
        with Session(engine) as db:
            r = db.get(KV, PROVIDERS_OFF_KEY)
            if r:
                r.value = json.dumps(sorted(off))
            else:
                db.add(KV(key=PROVIDERS_OFF_KEY, value=json.dumps(sorted(off))))
            db.commit()
        return {"provider": provider_id, "enabled": enabled}

    def set_enabled(self, pid: str, enabled: bool) -> dict:
        info = self.plugins.get(pid)
        if not info:
            raise KeyError(pid)
        if enabled:
            info.state, info.fails, info.error, info.last_error = \
                State.OK, 0, "", ""
        else:
            info.state = State.DISABLED
        return info.public()

    # ---- config por plugin (KV, sin tocar los ajustes del core) ----------

    def get_config(self, pid: str) -> dict:
        from sqlmodel import Session
        with Session(engine) as db:
            r = db.get(KV, CONFIG_PREFIX + pid)
        try:
            return json.loads(r.value) if r else {}
        except ValueError:
            return {}

    def set_config(self, pid: str, patch: dict) -> dict:
        from sqlmodel import Session
        cfg = self.get_config(pid)
        cfg.update(patch)
        with Session(engine) as db:
            r = db.get(KV, CONFIG_PREFIX + pid)
            if r:
                r.value = json.dumps(cfg)
            else:
                db.add(KV(key=CONFIG_PREFIX + pid, value=json.dumps(cfg)))
            db.commit()
        return cfg


class PluginApi:
    """La única superficie que ve un plugin. Escopada a su id."""

    def __init__(self, plugin_id: str, registry: Registry) -> None:
        self.id = plugin_id
        self._reg = registry

    def add_provider(self, provider: Provider, timeout: float = CALL_TIMEOUT) -> None:
        self._reg.add_provider(self.id, provider, timeout)

    def add_router(self, router: APIRouter) -> None:
        self._reg.add_router(self.id, router)

    def on_startup(self, fn) -> None:
        self._reg.add_hook(self.id, "startup", fn)

    def on_shutdown(self, fn) -> None:
        self._reg.add_hook(self.id, "shutdown", fn)

    def config(self) -> dict:
        return self._reg.get_config(self.id)

    def set_config(self, patch: dict) -> dict:
        return self._reg.set_config(self.id, patch)


# registro global del proceso (lo puebla server.py en el lifespan)
registry = Registry()
