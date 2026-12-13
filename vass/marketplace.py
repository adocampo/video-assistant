"""Plugin marketplace: remote catalog in the Music Assistant style.

The catalog is a `catalog.json` served from any URL (by default the official
repo adocampo/video-assistant-plugins). VASS downloads it, lists what's left
to install and, at the admin's request, runs `pip install` in its own venv
and loads the plugin **hot** (entry-point rescan, no restart).

Like everything that smells of third parties, it comes with guardrails: the
catalog is fetched with timeout and cache, a down or invalid catalog never
prevents seeing the installed plugins, and a pip that blows up returns the
log, not an exception to the core.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time

import httpx
from sqlmodel import Session

from .db import KV, engine
from .plugins import registry

log = logging.getLogger("vass.marketplace")

CATALOG_KEY = "marke…lace"
INSTALL_KEY = "plugin.{pid}.install"  # which pkg/pip got installed (for update/uninstall)
DEFAULT_URL = ("https://raw.githubusercontent.com/"
               "adocampo/video-assistant-plugins/main/catalog.json")
FETCH_TIMEOUT = 10.0
PIP_TIMEOUT = 300.0
CACHE_TTL = 300.0

_cache: dict = {"url": "", "ts": 0.0, "plugins": [], "error": ""}


def config() -> dict:
    with Session(engine) as db:
        r = db.get(KV, CATALOG_KEY)
    cfg = {"enabled": True, "url": ""}
    try:
        cfg.update(json.loads(r.value) if r else {})
    except ValueError:
        pass
    if not cfg.get("url"):
        cfg["url"] = DEFAULT_URL
    return cfg


def set_config(patch: dict) -> dict:
    cfg = config()
    if "enabled" in patch:
        cfg["enabled"] = bool(patch["enabled"])
    if "url" in patch:
        url = str(patch["url"]).strip()
        cfg["url"] = url or DEFAULT_URL
    with Session(engine) as db:
        r = db.get(KV, CATALOG_KEY)
        v = json.dumps({"enabled": cfg["enabled"], "url": cfg["url"]})
        if r:
            r.value = v
        else:
            db.add(KV(key=CATALOG_KEY, value=v))
        db.commit()
    _cache["ts"] = 0.0  # URL changed: cache out
    return config()


async def _fetch(url: str) -> dict:
    async with httpx.AsyncClient(timeout=FETCH_TIMEOUT,
                                  follow_redirects=True) as c:
        r = await c.get(url)
        r.raise_for_status()
        return r.json()


async def catalog(force: bool = False) -> dict:
    """Catalog entries merged with local state. Never blows up."""
    cfg = config()
    if not cfg["enabled"]:
        return {"ok": True, "disabled": True, "url": cfg["url"], "plugins": []}
    now = time.monotonic()
    if not force and _cache["url"] == cfg["url"] and now - _cache["ts"] < CACHE_TTL:
        entries, error, ok = _cache["plugins"], _cache["error"], not _cache["error"]
    else:
        try:
            data = await _fetch(cfg["url"])
            entries = [e for e in (data.get("plugins") or [])
                       if isinstance(e, dict) and e.get("domain") and e.get("pip")]
            error, ok = "", True
        except Exception as e:  # noqa: BLE001 — catalog down ≠ drama
            log.warning("marketplace: catalog unreachable: %s", e)
            entries, error, ok = _cache["plugins"], f"{type(e).__name__}: {e}", False
        _cache.update(url=cfg["url"], ts=now, plugins=entries, error=error)
    installed = {p["id"]: p for p in registry.status()}
    out = []
    for e in entries:
        inst = installed.get(e["domain"])
        out.append({
            **e,
            "installed": inst is not None,
            "installed_version": inst["version"] if inst else "",
            "update_available": bool(inst and e.get("version")
                                     and inst["version"] != e["version"]),
        })
    return {"ok": ok, "disabled": False, "url": cfg["url"],
            "error": error, "plugins": out}


async def _pip(*args) -> tuple[bool, str]:
    """pip in a subprocess: if it blows up, returns the log, not an exception."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), PIP_TIMEOUT)
    except (asyncio.TimeoutError, TimeoutError):
        proc.kill()
        return False, "pip timeout"
    return proc.returncode == 0, (out or b"").decode(errors="replace")[-2000:]


def _record_install(pid: str, entry: dict) -> None:
    with Session(engine) as db:
        key = INSTALL_KEY.format(pid=pid)
        v = json.dumps({"pkg": entry.get("pkg", pid), "pip": entry.get("pip", "")})
        r = db.get(KV, key)
        if r:
            r.value = v
        else:
            db.add(KV(key=key, value=v))
        db.commit()


def _install_record(pid: str) -> dict:
    with Session(engine) as db:
        r = db.get(KV, INSTALL_KEY.format(pid=pid))
    try:
        return json.loads(r.value) if r else {}
    except ValueError:
        return {}


async def _entry(domain: str) -> dict:
    cat = await catalog()
    for e in cat["plugins"]:
        if e["domain"] == domain:
            return e
    raise LookupError(f"the catalog has no plugin '{domain}'")


async def install(domain: str) -> dict:
    entry = await _entry(domain)
    ok, out = await _pip("install", entry["pip"])
    if not ok:
        raise RuntimeError(f"pip install failed:\n{out}")
    _record_install(domain, entry)
    loaded = await registry.rescan()
    return {"installed": domain, "loaded": domain in loaded,

            "plugin": registry.plugins[domain].public()
            if domain in registry.plugins else None}


async def uninstall(domain: str) -> dict:
    rec = _install_record(domain)
    pkg = rec.get("pkg") or (await _entry(domain)).get("pkg", domain)
    await registry.drop(domain)
    ok, out = await _pip("uninstall", "-y", pkg)
    if not ok:
        raise RuntimeError(f"pip uninstall failed:\n{out}")
    return {"uninstalled": domain}


async def update(domain: str) -> dict:
    entry = await _entry(domain)
    ok, out = await _pip("install", "--upgrade", entry["pip"])
    if not ok:
        raise RuntimeError(f"pip update failed:\n{out}")
    _record_install(domain, entry)
    await registry.drop(domain)
    await registry.rescan()
    return {"updated": domain,
            "plugin": registry.plugins[domain].public()
            if domain in registry.plugins else None}
