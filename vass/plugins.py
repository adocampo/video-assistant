"""Video Assistant plugin system (in-process, with guardrails).

A plugin is a module/package with a `register(api)` function discovered by
entry-point (group `vass.plugins`) or by .py file in VASS_PLUGINS_DIR. The
plugin only knows the `api` (PluginApi) it's handed: through it it registers
everything (content providers, FastAPI routers, startup/shutdown hooks).

The core NEVER calls a plugin's code raw: every call goes through the
dispatcher, which guarantees a broken plugin adds zero functionality but also
zero dysfunction:

  - failed import/register  → plugin in FAILED, the core starts anyway;
  - every call is wrapped in try/except + asyncio.wait_for (timeout);
  - N consecutive failures  → circuit breaker: the plugin goes to FAILED and
    is skipped (with half-open retries when cold) until restart or manual
    reactivation from /api/plugins;
  - search is fan-out: a provider that blows up contributes only 0 results.

Data conventions (JSON-affinity, the core doesn't interpret them further):
  item    = {"ref": str, "title": str, "poster": str|None, ...}  — `ref` is
            opaque to the core: the plugin itself produces and consumes it.
  resolve = {"url": str, "headers": {..}?} — what a player needs.
"""
from __future__ import annotations

import asyncio
import importlib.metadata
import importlib.util
import inspect
import json
import logging
import struct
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
CALL_TIMEOUT = 15.0        # s per provider call (search/resolve)
DETAIL_TIMEOUT = 30.0      # s for detail(): it may paginate whole catalogs
                           # (an RNE program with 2400 episodes takes ~10)
HOOK_TIMEOUT = 30.0        # s per startup/shutdown hook
FAIL_THRESHOLD = 5         # consecutive failures before disabling
COOLDOWN = 60.0            # s until the next half-open attempt
CONFIG_PREFIX = "plugin."  # KV key of each plugin's config
PROVIDERS_OFF_KEY = "plugin.providers_off"  # KV: manually turned-off providers
ICON_SIZES = (240, 512)    # square PNGs the installer accepts for manifest `icon`


class State(str, Enum):
    OK = "ok"
    DEGRADED = "degraded"   # alive, but some hook failed
    FAILED = "failed"       # circuit breaker or load failure
    DISABLED = "disabled"   # turned off by hand


class Provider(Protocol):
    """Content provider (what YouTube will be: search and resolve).

    It may optionally expose:
      * `browse(query: str|None, limit, offset=0) -> list[item]`: if it does,
        it appears as one more navigable source in /api/browse (the Browse
        grid treats native and plugin-provided the same). The `offset` is
        optional: those who don't declare it still work, but only their first
        page can be requested (the SPA doesn't offer them «load more»).
        Those who declare it must return the [offset, offset+limit) slice of
        their catalog, in a stable order between calls.
      * `detail(ref) -> dict`: full card of an item (synopsis, cast,
        audio/subtitle tracks…). The SPA opens a card instead of playing
        blind when the provider has one.
      * `sections() -> list[{id, title, icon?}]` + `section(id, limit,
        offset=0) -> list[item]`: the provider's own corners in the Plugins
        hub (YouTube's «Canales / Tus vídeos / …»). Both are needed for the
        card; items ride the usual shape and open the usual ficha.
    And it may declare `media` ('movie' | 'show' | 'tv') so the SPA knows in
    which filter to offer it without guessing, and `ref_prefixes`
    (e.g. `["yt:"]`): the ref prefixes its `resolve` accepts, so the core can
    hand it external refs (a TMDB trailer is `yt:<id>`) by declaration —
    never by a hardcoded brand name."""

    id: str
    title: str

    async def search(self, query: str, limit: int) -> list[dict]: ...

    async def resolve(self, ref: str) -> dict: ...


@dataclass
class _Reg:
    """What a plugin registered (everything tagged with the plugin id)."""
    providers: dict[str, tuple[Provider, float]] = field(default_factory=dict)
    routers: list[APIRouter] = field(default_factory=list)
    startup: list = field(default_factory=list)
    shutdown: list = field(default_factory=list)


@dataclass
class PluginInfo:
    id: str
    version: str = ""
    state: State = State.OK
    error: str = ""            # last visible error (load or circuit breaker)
    fails: int = 0             # consecutive failures (circuit breaker)
    last_error: str = ""       # last error in calls
    last_fail_ts: float = 0.0
    half_open: bool = False    # True while probing after the cooldown
    manifest: dict = field(default_factory=dict)
    dir: str = ""              # package dir: where manifest.json lives, so
                               # the manifest's local assets (icon) resolve
    icon_error: str = ""       # why the manifest's `icon` was rejected ('' = ok)
    modules: list[str] = field(default_factory=list)
                               # top-level import names owned by the plugin's
                               # own dist: what drop() purges from sys.modules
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
            # the plugin's own square icon (manifest `icon`: a file shipped
            # inside the package). The SPA gets the serving URL, not the path:
            # GET /api/plugins/{id}/icon answers it. Empty = no icon (none
            # declared, or one rejected by the policy), the plugin card keeps
            # the generic puzzle piece; `icon_error` says why when rejected.
            "icon": (f"/api/plugins/{self.id}/icon"
                     if self.manifest.get("icon") and not self.icon_error else ""),
            "icon_error": self.icon_error,
            # capability declarations from the manifest as-is (e.g.
            # {"browse": false}: not a navigable source) and the resolved
            # answer: the SPA hides the plugin from the «add source» popup
            # by the declaration, never by a hardcoded brand name
            "capabilities": self.manifest.get("capabilities") or {},
            "navigable": declares_navigable(self),
            # configuration schema the SPA renders as a generic form
            # ([{key, type, label, required, help}]); the plugin declares it
            # in its manifest and reads it via api.config()
            "config_schema": self.manifest.get("config", []),
            # prefix of the plugin's own router (/api/x-tve…): the SPA uses
            # it for the <router>/login + <router>/status login convention
            "router": next((r.prefix for r in self.reg.routers if r.prefix), ""),
        }


def _accepts_offset(fn) -> bool:
    """Does the provider's browse() accept a third argument (offset)? Old
    plugins —browse(query, limit)— still work: they simply don't paginate and
    the SPA doesn't offer them «load more». The new contract is
    browse(query, limit, offset=0): third positional, with or without default."""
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


def _accepts_genre(fn) -> bool:
    """Does the provider's browse() accept a `genre` keyword? The contract is
    browse(query, limit, offset=0, genre=None): a provider that declares it
    filters at the source and the core trusts its answer (genre_filtered).
    Old plugins —no genre in the signature— keep working untouched: the house
    then filters their rows by the genre field the items carry (docs/plugins.md).
    Keyword with default, detected by signature like the offset."""
    if not callable(fn):
        return False
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return True
    p = params.get("genre")
    return bool(p) and p.kind in (p.KEYWORD_ONLY, p.POSITIONAL_OR_KEYWORD)


def _accepts_page(fn) -> bool:
    """Does the provider's detail() accept a second argument (page)? Old
    plugins —detail(ref)— keep working: their card is one page and the SPA
    never sees episodes_more from them. The new contract is
    detail(ref, page=0): second positional, with or without default."""
    if not callable(fn):
        return False
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    return any(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
               for p in params[1:])


def _providers_off() -> set[str]:
    """Providers turned off by hand from the sources screen. The read is
    proof against everything: with no DB available (cold tests) it acts as if
    none were off, which is the default state."""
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
        info.error = (f"disabled after {info.fails} failures "
                      f"(last: {info.last_error})")
        log.warning("plugin %s: circuit breaker → %s", info.id, info.error)


async def _run(fn, *args, timeout: float, **kwargs):
    """Calls fn (sync or async) with a timeout; cancellations pass through."""
    r = fn(*args, **kwargs)
    if inspect.isawaitable(r):
        return await asyncio.wait_for(r, timeout)
    return r


def _read_manifest(module) -> dict:
    """manifest.json in the Music Assistant style: metadata for the UI.

    Packages: manifest.json inside the package. Single-file drop-in:
    <stem>.manifest.json next to it. Fields: name, description, version,
    provides, stage, documentation. An invalid manifest doesn't take the
    plugin down: it's ignored with a warning.
    """
    try:
        f = Path(module.__file__).with_name("manifest.json")
        if not f.is_file():
            f = Path(module.__file__).with_suffix(".manifest.json")
        if not f.is_file():
            return {}
        data = json.loads(f.read_text())
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001 — pretty metadata, not critical
        log.warning("plugin %s: invalid manifest.json: %s",
                    getattr(module, "__name__", "?"), e)
        return {}


def _owned_toplevels(module) -> list[str]:
    """Top-level import names that belong to the plugin's OWN distribution.

    This is what drop() purges from sys.modules, so the answer comes from the
    installed metadata (which dist ships which top-level), never from a name
    guess: a plugin's third-party deps — yt_dlp and friends — share the
    process but not the dist, and their modules must survive the plugin's
    update (the core and the other plugins keep importing them). A dep that
    merely shares a name prefix with the plugin is never collateral damage.
    """
    top = getattr(module, "__name__", "").split(".")[0]
    if not top:
        return []
    try:
        pkgs = importlib.metadata.packages_distributions()
    except Exception:  # noqa: BLE001 — metadata is best-effort: own module at least
        return [top]
    mine = set(pkgs.get(top, ()))
    owned = {top}
    if mine:  # every top-level shipped by the same dist (multi-package plugins)
        owned |= {m for m, dists in pkgs.items() if mine & set(dists)}
    return sorted(owned)


def _purge_modules(toplevels) -> int:
    """Drop the plugin's own modules (and submodules) from sys.modules.

    The stale-module fix (va-yt, 17-dic, with evidence): pip installs the new
    version on disk but Python keeps serving the old module from memory until
    restart — the log announces the manifest's fresh version while the code
    running is the old one. With these gone, the rescan's ep.load() re-imports
    from disk and an update from the marketplace takes effect without
    restarting the server."""
    tops = {t for t in toplevels if t}
    gone = 0
    for name in list(sys.modules):
        if name.split(".")[0] in tops:
            sys.modules.pop(name, None)
            gone += 1
    return gone


def icon_problem(icon_dir: str, name: str) -> str:
    """'' when the manifest's `icon` is a square PNG at an allowed size; a
    clear reason otherwise (the plugin then rides the neutral glyph).

    The icon policy lives here, in the installer, not in the SPA: a plugin
    ships ONE master square (240×240 or 512×512) and the core scales it to
    every size it uses (corner badge, source row, card, TV legend). The core
    never invents a brand — and it doesn't serve art it can't trust either:
    a non-square, wrong-size or non-PNG icon is rejected at load with a
    message the marketplace surfaces, and the plugin keeps working."""
    try:
        f = (Path(icon_dir) / name).resolve()
        f.relative_to(Path(icon_dir).resolve())  # the manifest can't escape
    except (ValueError, OSError):
        return "the icon escapes the plugin package"
    if not f.is_file():
        return "the icon file isn't inside the package"
    with open(f, "rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return "the icon is not a PNG"
    w, h = struct.unpack(">II", head[16:24])
    if w != h:
        return f"the icon must be square (got {w}×{h})"
    if w not in ICON_SIZES:
        want = " or ".join(f"{s}×{s}" for s in ICON_SIZES)
        return f"the icon must be {want} (got {w}×{w})"
    return ""


def declares_navigable(info: PluginInfo) -> bool:
    """Does the manifest allow this plugin as a navigable source?

    The manifest's `capabilities: {"browse": false}` opts the whole plugin
    out of the Browse listings and the «add source» popup — the owner's
    YouTube case: a provider you search and play, not a catalog you browse.
    Only an explicit false opts out; a missing key or garbage value rides
    the default (navigable if its providers implement browse()). The
    declaration silences the listings, never the dispatcher: the provider's
    own browse() keeps answering whoever already holds the reference (the
    Discover row samples live channels through it)."""
    caps = info.manifest.get("capabilities")
    if not isinstance(caps, dict):
        return True
    return caps.get("browse", True) is not False


class Registry:
    """Live plugin registry + dispatcher with all the guardrails."""

    def __init__(self) -> None:
        self.plugins: dict[str, PluginInfo] = {}
        self._app: FastAPI | None = None

    # ---- loading -------------------------------------------------------

    async def load(self, app: FastAPI | None) -> None:
        """Discovers and registers plugins. A broken plugin never prevents startup."""
        self._app = app
        for pid, loader, version in self._discover():
            await self._load_one(pid, loader, version)

    async def _load_one(self, pid: str, loader, version: str) -> PluginInfo:
        modules: list[str] = []
        try:
            self.plugins[pid] = PluginInfo(id=pid)
            module = loader()
            # banked before anything can fail: if the module made it into
            # sys.modules, drop() must know its names to purge it later
            modules = _owned_toplevels(module)
            self.plugins[pid].modules = modules
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError("the module doesn't expose register(api)")
            api = PluginApi(pid, self)
            await _run(register, api, timeout=HOOK_TIMEOUT)
            info = self.plugins[pid]
            info.manifest = _read_manifest(module)
            mod_file = getattr(module, "__file__", None)
            info.dir = str(Path(mod_file).parent) if mod_file else ""
            icon_name = (info.manifest.get("icon") or "").strip()
            if icon_name:  # the installer owns the icon policy (see icon_problem)
                info.icon_error = icon_problem(info.dir, icon_name)
                if info.icon_error:
                    log.warning("plugin %s: icon rejected: %s", pid, info.icon_error)
            info.version = (info.manifest.get("version") or version
                            or str(getattr(module, "__version__", "")))
            domain = info.manifest.get("domain")
            if domain and domain != pid:
                log.warning("plugin %s: the manifest's domain (%s) doesn't match",
                            pid, domain)
            log.info("plugin %s v%s loaded (%d providers)", pid,
                     info.version or "?", len(info.reg.providers))
            return info
        except Exception as e:  # noqa: BLE001 — isolation is the job
            log.exception("plugin %s: failed to load", pid)
            info = PluginInfo(id=pid, state=State.FAILED, version=version,
                              error=f"didn't load: {type(e).__name__}: {e}",
                              modules=modules)  # a half-loaded module is still in memory
            self.plugins[pid] = info
            return info

    async def rescan(self) -> list[str]:
        """Loads freshly installed entry-points (pip install hot)."""
        import importlib
        importlib.invalidate_caches()
        newly = []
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
            newly.append(pid)
        return newly

    async def drop(self, pid: str) -> None:
        """Unloads a plugin hot (before pip uninstall/upgrade).

        The plugin's own modules leave sys.modules too: without the purge the
        next ep.load() hands back the cached module and an update silently
        keeps running the old code (the log says the new version — it comes
        from the fresh manifest — while memory serves the old one). The
        rescan right after a drop re-imports the entry point from disk."""
        info = self.plugins.pop(pid, None)
        if not info:
            return
        for fn in info.reg.shutdown:
            try:
                await _run(fn, timeout=HOOK_TIMEOUT)
            except Exception:  # noqa: BLE001
                log.exception("plugin %s: shutdown hook in drop", pid)
        if (purged := _purge_modules(info.modules)):
            log.info("plugin %s: %d module(s) purged from memory (%s)",
                     pid, purged, ", ".join(info.modules))

    def _discover(self) -> list[tuple[str, Any, str]]:
        """(id, loading callable, version) from entry-points and loose files."""
        found: list[tuple[str, Any, str]] = []
        for ep in importlib.metadata.entry_points(group=ENTRY_GROUP):
            found.append((ep.name, ep.load, ""))
        plug_dir = Path(vass_config.DATA_DIR) / "plugins"
        if plug_dir.is_dir():
            for f in sorted(plug_dir.glob("*.py")):
                if f.stem in {pid for pid, _, _ in found}:
                    log.warning("plugin %s: the .py on disk ignores the already-loaded one", f.stem)
                    continue

                def loader(f=f):
                    spec = importlib.util.spec_from_file_location(
                        f"vass_plugin_{f.stem}", f)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = mod  # dataclasses/pickle demand it
                    spec.loader.exec_module(mod)
                    return mod

                found.append((f.stem, loader, ""))
        return found

    # ---- registration (what PluginApi does) -----------------------------

    def add_provider(self, pid: str, provider: Provider, timeout: float) -> None:
        info = self.plugins[pid]
        if not getattr(provider, "id", ""):
            raise ValueError("the provider needs an `id`")
        if provider.id in self._provider_owner():
            raise ValueError(f"duplicate provider: {provider.id}")
        info.reg.providers[provider.id] = (provider, timeout)

    def add_router(self, pid: str, router: APIRouter) -> None:
        if self._app is None:
            raise RuntimeError("routers are only registered during load()")
        # plugins load in the lifespan, when the SPA catch-all is already
        # registered; if we didn't insert them before, the SPA would swallow
        # any plugin route (Starlette matches in registration order).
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
            raise ValueError("the hook must be callable")
        getattr(self.plugins[pid].reg, kind).append(fn)

    def _provider_owner(self) -> dict[str, str]:
        return {p.id: info.id for info in self.plugins.values()
                for p, _ in info.reg.providers.values()}

    def owner_of(self, provider_id: str) -> str | None:
        return self._provider_owner().get(provider_id)

    # ---- lifecycle -------------------------------------------------

    async def startup(self) -> None:
        for info in self.plugins.values():
            if info.state in (State.FAILED, State.DISABLED):
                continue
            for fn in info.reg.startup:
                try:
                    await _run(fn, timeout=HOOK_TIMEOUT)
                except Exception as e:  # noqa: BLE001
                    info.state = State.DEGRADED
                    log.exception("plugin %s: startup hook failed", info.id)
                    info.last_error = f"startup: {type(e).__name__}: {e}"

    async def shutdown(self) -> None:
        for info in self.plugins.values():
            for fn in info.reg.shutdown:
                try:
                    await _run(fn, timeout=HOOK_TIMEOUT)
                except Exception:  # noqa: BLE001
                    log.exception("plugin %s: shutdown hook failed", info.id)

    # ---- dispatcher with circuit breaker -------------------------------

    def _usable(self, info: PluginInfo) -> bool:
        """Can it be called? FAILED gets half-open retries."""
        if info.state is State.DISABLED:
            return False
        if info.state is State.FAILED:
            if time.monotonic() - info.last_fail_ts < COOLDOWN:
                return False
            info.half_open = True  # one cold attempt; if it fails, back to FAILED
        return True

    async def call(self, info: PluginInfo, coro, fallback: Any = None,
                   timeout: float = CALL_TIMEOUT):
        if not self._usable(info):
            coro.close()  # if we don't call it, don't leave it unawaited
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
        if info.half_open:  # the cold attempt worked: back in service
            info.state, info.half_open, info.fails, info.error = \
                State.OK, False, 0, ""
            log.info("plugin %s: recovered", info.id)
        elif info.fails:
            info.fails = 0
        return r

    # ---- high-level API for the core -----------------------------------

    async def search_all(self, query: str, limit: int = 20) -> list[dict]:
        """Fan-out to all providers; the ones that blow up contribute nothing.
        Each group carries provider, plugin_id and detail (if the provider has
        a card) so the SPA knows whether to open a card or play directly."""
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
            why = info.last_error or "unavailable"
            return {"title": prov.title, "items": [], "error": why}
        return {"title": prov.title, "items": r or []}

    async def search_in(self, provider_id: str, query: str,
                        limit: int = 10) -> list[dict]:
        """Search one named provider (the «where» band jumps into a single
        plugin, not into the whole house)."""
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry

            async def go(prov=prov):
                return await prov.search(query, limit)

            r = await self.call(info, go(), fallback=None,
                                timeout=max(timeout, 10.0))
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            return r or []
        raise LookupError(f"unknown provider: {provider_id}")

    async def resolve(self, provider_id: str, ref: str) -> dict:
        if provider_id in _providers_off():
            raise LookupError(f"provider {provider_id} is turned off")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry

            async def go(prov=prov):
                return await prov.resolve(ref)

            # the provider's own registered timeout, like browse: a plugin
            # whose resolve drives a browser (va-prm's playback courier)
            # honestly needs more than the 15 s default
            r = await self.call(info, go(), timeout=max(timeout, 10.0))
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            return r
        raise LookupError(f"unknown provider: {provider_id}")

    async def playback_requirements(self, provider_id: str, ref: str) -> dict | None:
        """Side-effect-free description of what playing `ref` needs (V3 §4,
        the P contract): e.g. {"key_system": "com.widevine.alpha"} when the
        content is DRM. A provider that doesn't declare it answers None —
        absence of metadata preserves the legacy behavior, so the core never
        invents DRM from target hints or client capabilities. A broken
        provider contributes nothing (None) and never blocks: the call goes
        through the same dispatcher isolation as every other one."""
        if provider_id in _providers_off():
            return None
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "playback_requirements", None)
            if not callable(fn):
                return None               # not declared: legacy behavior

            async def go(prov=prov, fn=fn):
                return await fn(ref)

            return await self.call(info, go(), fallback=None, timeout=timeout)
        return None                       # unknown provider: resolve will 404

    async def open_playback(self, provider_id: str, ref: str,
                            playback_id: str) -> dict | None:
        """V5/P contract: open the playback for `ref` bound to a VA-generated
        `playback_id`, so the exact resource can be released later. Returns
        the same description shape as `resolve`; None means the provider
        doesn't support individual release — the caller falls back to plain
        resolve and the release stays untracked (honest `active`). Unlike
        the fire-and-forget readers, business errors PROPAGATE (P3.1): a
        «busy» must never silently degrade into a legacy resolve that would
        replace someone else's live emission."""
        if provider_id in _providers_off():
            return None
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "open_playback", None)
            if not callable(fn):
                return None               # not declared: legacy resolve
            r = await asyncio.wait_for(fn(ref, playback_id=playback_id),
                                       timeout)
            if r is None:
                return None               # provider declines: legacy road
            return r
        return None

    async def release_playback(self, provider_id: str,
                               playback_id: str) -> str | None:
        """V5/P contract: release exactly the playback VA opened under
        `playback_id`. The provider answers released / already_released /
        pending / unknown; None means it never supported individual release
        (or is gone) — the caller reports `unknown`, never a false success."""
        if provider_id in _providers_off():
            return None
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "release_playback", None)
            if not callable(fn):
                return None

            async def go(prov=prov, fn=fn):
                return await fn(playback_id)

            r = await self.call(info, go(), fallback=None, timeout=timeout)
            t = str(r or "")
            return t if t in ("released", "already_released", "pending",
                              "unknown") else ("unknown" if r is not None
                                               else None)
        return None

    async def detail(self, provider_id: str, ref: str, page: int = 0) -> dict:
        """Card of an item (metadata + tracks), if the provider has one.
        `page` is the second page of a paging card (contract:
        detail(ref, page=0), detected by signature like browse's offset):
        a provider that doesn't take it simply keeps answering its one card."""
        if provider_id in _providers_off():
            raise LookupError(f"provider {provider_id} is turned off")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "detail", None)
            if not callable(fn):
                raise LookupError(f"provider {provider_id} has no card")
            paged = page > 0 and _accepts_page(fn)

            async def go():
                if paged:
                    return await fn(ref, page)
                return await fn(ref)

            # detail may paginate whole catalogs: its own headroom
            r = await self.call(info, go(), fallback=None,
                                timeout=max(timeout, DETAIL_TIMEOUT))
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            return r
        raise LookupError(f"unknown provider: {provider_id}")

    # ---- navigation (navigable source for Browse) ------------------------

    def browsable(self) -> list[dict]:
        """Navigable plugin sources: [{id, title, plugin, plugin_id,
        media, detail}]. `media` ('movie' | 'show' | 'tv' | '') says what
        type of content it is (the SPA offers it in the matching filter);
        `detail` says whether the provider has a card (the SPA opens a card
        instead of playing blind). The dead and turned-off ones don't count."""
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
                        # the manifest can opt the plugin out of the source
                        # listings (capabilities.browse: false): the Browse
                        # root skips those, the live samplers don't care
                        "navigable": declares_navigable(info),
                    })
        return out

    def navigable(self, provider_id: str) -> bool:
        """Does the provider's plugin allow it as a navigable source? The
        guard for the browse endpoint: a plugin that declared
        `capabilities.browse: false` answers 404 here, so a stale link or a
        hand-typed URL degrades with a clear message instead of painting a
        grid the owner asked to hide. Unknown provider: False."""
        for info in self.plugins.values():
            if provider_id in info.reg.providers:
                return declares_navigable(info)
        return False

    def browse_pages(self, provider_id: str) -> bool:
        """Does the provider accept offset in browse()? The SPA only offers
        «load more» if it does: old plugins (browse(query, limit)) keep
        working, but their first page is the only one there is."""
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if entry:
                return _accepts_offset(getattr(entry[0], "browse", None))
        return False

    def browse_honors_genre(self, provider_id: str) -> bool:
        """Does the provider's browse() take the optional `genre` keyword
        (filter at the source)? The browse endpoint reports it as
        `genre_filtered` so the SPA knows whether to trust the rows or filter
        them itself by the genre field they carry."""
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if entry:
                return _accepts_genre(getattr(entry[0], "browse", None))
        return False

    async def browse(self, provider_id: str, query: str | None,
                     limit: int, offset: int = 0, genre: str = "") -> list[dict]:
        if provider_id in _providers_off():
            raise LookupError(f"provider {provider_id} is turned off")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "browse", None)
            if not callable(fn):
                raise LookupError(f"provider {provider_id} cannot be browsed")
            paged = _accepts_offset(fn)
            if offset > 0 and not paged:
                # the provider doesn't paginate: past the first page there's
                # nothing to give it (better empty than repeating the same page)
                return []
            gkwd = bool(genre) and _accepts_genre(fn)

            async def go():
                args = [query, limit] + ([offset] if paged else [])
                if gkwd:
                    return await fn(*args, genre=genre)
                return await fn(*args)

            r = await self.call(info, go(), fallback=None, timeout=timeout)
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            return r or []
        raise LookupError(f"unknown provider: {provider_id}")

    # ---- hub sections (the Plugins tab as a hub of what plugins offer) ------
    # A provider may declare its own corners of the app: sections() lists them
    # ([{id, title, icon?}]) and section(id, limit, offset) fills one with
    # items in the usual shape (ref/title/poster…). The Plugins tab shows a
    # card per provider that declares BOTH (a section you can't fill is no
    # section), and the SPA opens the usual ficha on click. Providers that
    # don't declare them simply don't get a card: graceful by construction.

    def has_detail(self, provider_id: str) -> bool:
        """Does the provider paint its own card? Without one the core still
        gives the item a ficha: what the resolve announces (see
        playback.announced_card)."""
        entry = next((i.reg.providers.get(provider_id)
                      for i in self.plugins.values()
                      if provider_id in i.reg.providers), None)
        return bool(entry) and callable(getattr(entry[0], "detail", None))

    def has_sections(self, provider_id: str) -> bool:
        entry = next((i.reg.providers.get(provider_id)
                      for i in self.plugins.values()
                      if provider_id in i.reg.providers), None)
        if not entry:
            return False
        prov, _ = entry
        return (callable(getattr(prov, "sections", None))
                and callable(getattr(prov, "section", None)))

    def section_sources(self) -> list[dict]:
        """Providers that declare hub sections: [{id, title, plugin,
        plugin_id}]. Discover's «Continue watching» row asks these for the
        apartados that lend their rows to it (the `discover` flag — see
        docs/plugins.md). The dead and turned-off ones don't count."""
        out = []
        for info in self._live_plugins():
            for prov, _ in info.reg.providers.values():
                if prov.id in _providers_off():
                    continue
                if (callable(getattr(prov, "sections", None))
                        and callable(getattr(prov, "section", None))):
                    out.append({"id": prov.id,
                                "title": getattr(prov, "title", prov.id),
                                "plugin": info.manifest.get("name", info.id),
                                "plugin_id": info.id})
        return out

    def live_provider_ids(self) -> set[str]:
        """Every provider id the house can still play through: live plugins
        minus the hand-turned-off providers. Discover filters its cached rows
        against this set, so a disabled plugin leaves nothing to click."""
        off = _providers_off()
        return {pid for info in self._live_plugins()
                for pid in info.reg.providers if pid not in off}

    def where_map(self, kind: str) -> dict[int, list[dict]]:
        """TMDB provider id → the live VA providers that cover it, for a card
        of `kind` ("movie" | "tv"). A provider declares `tmdb_providers: [541]`
        (the TMDB watch-provider ids of the service it fronts: rtve is 541 in
        Spain, TVP VOD is another number in Poland — the core hardcodes
        nothing, the plugin knows its own service). A provider that declares
        `media` answers only that kind (the movie provider for a movie card);
        one that doesn't answers whatever kind it was declared on — va-tve
        keys its two catalog providers by hand and stays out of the grids.
        This is what turns a TMDB «where» logo into a one-click jump into
        the plugin."""
        want_media = {"movie": "movie", "tv": "show"}.get(kind, "")
        out: dict[int, list[dict]] = {}
        for info in self._live_plugins():
            for prov, _ in info.reg.providers.values():
                if prov.id in _providers_off():
                    continue
                pm = getattr(prov, "media", "")
                if pm and want_media and pm != want_media:
                    continue
                for pid in getattr(prov, "tmdb_providers", ()) or ():
                    out.setdefault(int(pid), []).append(
                        {"provider": prov.id,
                         "plugin_id": info.id,
                         "plugin": info.manifest.get("name", info.id),
                         "title": getattr(prov, "title", prov.id)})
        return out

    def cont_sources(self) -> list[dict]:
        """Every live provider that lends rows to Discover's «Continue
        watching»: [{id, title, plugin, plugin_id, has_sections}]. A plugin
        opts OUT with the provider attribute `continue_watching = False`
        (docs/plugins.md); not declaring it means yes. `has_sections` says
        whether the provider also speaks the hub contract — those may still
        lend announced rows through a `discover: true` apartado, but the
        plain VOD ones lend VA's own ledger either way, which is what puts
        Movistar, Pluto and friends in the row without a hub."""
        out = []
        for info in self._live_plugins():
            for prov, _ in info.reg.providers.values():
                if prov.id in _providers_off():
                    continue
                if not getattr(prov, "continue_watching", True):
                    continue
                out.append({"id": prov.id,
                            "title": getattr(prov, "title", prov.id),
                            "plugin": info.manifest.get("name", info.id),
                            "plugin_id": info.id,
                            "has_sections": bool(
                                callable(getattr(prov, "sections", None))
                                and callable(getattr(prov, "section", None)))})
        return out

    def _live_plugins(self) -> list["PluginInfo"]:
        """Enabled, healthy plugins: the ones every listing walks."""
        return [info for info in self.plugins.values()
                if info.state not in (State.DISABLED, State.FAILED)]

    def section_pages(self, provider_id: str) -> bool:
        """Does the provider's section() accept an offset? Same contract as
        browse(): without it the first page is all there is and the SPA
        doesn't offer «load more»."""
        entry = next((i.reg.providers.get(provider_id)
                      for i in self.plugins.values()
                      if provider_id in i.reg.providers), None)
        return _accepts_offset(getattr(entry[0], "section", None)) if entry else False

    async def sections(self, provider_id: str) -> list[dict]:
        if provider_id in _providers_off():
            raise LookupError(f"provider {provider_id} is turned off")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "sections", None)
            # the card needs both halves of the contract (see has_sections):
            # a provider that lists sections it can't fill isn't a hub provider
            if not callable(fn) or not callable(getattr(prov, "section", None)):
                raise LookupError(f"provider {provider_id} has no hub sections")

            async def go():
                return await fn()

            r = await self.call(info, go(), fallback=None, timeout=timeout)
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            # shape-guarded: an entry without id is nothing to open
            out = [s for s in (r or [])
                   if isinstance(s, dict) and s.get("id")]
            # per-section mutations ride the same honesty as the unsubscribe
            # flag: the endpoint is the declaration. A section may announce
            # `mutations` (the row actions the plugin can perform), but if the
            # plugin doesn't mount POST <router>/section/mutate the promise is
            # a dead button — so the core strips it and the grid wears nothing.
            serves = self._serves_section_mutations(info)
            for s in out:
                acts = s.get("mutations")
                if not serves or not isinstance(acts, list):
                    s.pop("mutations", None)
                    continue
                # an action without its id is nothing to send
                s["mutations"] = [m for m in acts
                                  if isinstance(m, dict) and m.get("action")]
                if not s["mutations"]:
                    s.pop("mutations", None)
            return out
        raise LookupError(f"unknown provider: {provider_id}")

    async def section(self, provider_id: str, section_id: str,
                      limit: int, offset: int = 0) -> list[dict]:
        if provider_id in _providers_off():
            raise LookupError(f"provider {provider_id} is turned off")
        for info in self.plugins.values():
            entry = info.reg.providers.get(provider_id)
            if not entry:
                continue
            prov, timeout = entry
            fn = getattr(prov, "section", None)
            if not callable(fn):
                raise LookupError(f"provider {provider_id} has no hub sections")
            paged = _accepts_offset(fn)
            if offset > 0 and not paged:
                return []   # past the first page there's nothing to give

            async def go():
                return (await fn(section_id, limit, offset) if paged
                        else await fn(section_id, limit))

            r = await self.call(info, go(), fallback=None, timeout=timeout)
            if r is None:
                raise LookupError(f"provider {provider_id} unavailable")
            return r or []
        raise LookupError(f"unknown provider: {provider_id}")

    # ---- status / manual control ----------------------------------------

    def _serves_post(self, info: PluginInfo, path: str) -> bool:
        """Does this plugin mount POST <router>/<path> on one of its own
        routers? The endpoint is the declaration (the va-yt 0.10.0 contract):
        a plugin that grows the route grows the UI without the core ever
        naming a brand. The answer comes from the plugin's own mounted
        routers — the SPA can't probe, an unmatched GET falls into the SPA
        catch-all and comes back HTML 200."""
        paths = {f"{r.prefix}/{path}" for r in info.reg.routers if r.prefix}
        if not paths:
            return False
        return any(getattr(route, "path", "") in paths
                   and "POST" in (getattr(route, "methods", None) or ())
                   for r in info.reg.routers for route in r.routes)

    def _serves_unsubscribe(self, info: PluginInfo) -> bool:
        return self._serves_post(info, "unsubscribe")

    def _serves_section_mutations(self, info: PluginInfo) -> bool:
        return self._serves_post(info, "section/mutate")

    def status(self) -> list[dict]:
        off = _providers_off()
        out = []
        for i in sorted(self.plugins.values(), key=lambda i: i.id):
            d = i.public()
            # «Dejar de seguir» UI: the plugin's own POST <router>/unsubscribe
            # is the declaration (the va-yt 0.10.0 contract). The SPA cannot
            # probe for it — an unmatched GET falls into the SPA catch-all and
            # answers HTML 200 — so the core reads the plugin's mounted routers.
            d["unsubscribe"] = self._serves_unsubscribe(i)
            # row actions per section (quitar de Ver más tarde, unlike…): the
            # plugin's own POST <router>/section/mutate is what makes the
            # sections' `mutations` declarations real (see sections())
            d["section_mutations"] = self._serves_section_mutations(i)
            d["providers_detail"] = [{
                "id": p.id, "title": getattr(p, "title", p.id),
                "media": str(getattr(p, "media", "") or ""),
                # effective browsability: the method AND the manifest letting
                # it be a source (capabilities.browse: false hides it from
                # every listing, the open-folder buttons included)
                "browsable": (callable(getattr(p, "browse", None))
                              and declares_navigable(i)),
                "detail": callable(getattr(p, "detail", None)),
                # hub card in the Plugins tab: needs sections() AND section()
                "sections": self.has_sections(p.id),
                # ref prefixes this provider resolves (e.g. ["yt:"]): the SPA
                # uses the declaration to hand external refs (a TMDB trailer)
                # to whoever can play them, without knowing any brand
                "ref_prefixes": [str(x)
                                 for x in (getattr(p, "ref_prefixes", None) or [])],
                "enabled": p.id not in off,
            } for p, _ in i.reg.providers.values()]
            out.append(d)
        return out

    # ---- per-provider switch --------------------------------------
    # The plugin is turned off whole with set_enabled; here it's refined: each
    # provider can stay off (it doesn't show in Browse/Search/TV nor resolves).
    # It's the user's preference, not the plugin's: it lives in the core's KV.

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

    # ---- per-plugin config (KV, without touching the core settings) ----------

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
    """The only surface a plugin sees. Scoped to its id."""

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


# process-global registry (populated by server.py in the lifespan)
registry = Registry()
