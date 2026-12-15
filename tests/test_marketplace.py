"""El marketplace: catálogo remoto con guardas, igual que el resto del sistema."""
import pytest

from vass import marketplace as mkt
from vass import plugins as P


@pytest.fixture(autouse=True)
def _sin_cache():
    mkt._cache.update(url="", ts=0.0, plugins=[], error="")
    yield


CAT = {"plugins": [
    {"domain": "vass_hello", "name": "H", "pip": "git+x", "pkg": "vass-hello",
     "version": "0.2.0", "stage": "beta"},
    {"domain": "otro", "name": "O", "pip": "git+y", "version": "1.0.0"},
    {"sin_domain": "papel mojado"},           # entrada inválida: fuera
]}


def _cfg(monkeypatch):
    monkeypatch.setattr(mkt, "config",
                        lambda: {"enabled": True, "url": "http://x/catalog.json"})


async def test_catalog_merges_installed(monkeypatch):
    _cfg(monkeypatch)

    async def fake_fetch(url):
        return CAT
    monkeypatch.setattr(mkt, "_fetch", fake_fetch)
    mkt.registry.plugins["vass_hello"] = P.PluginInfo(id="vass_hello", version="0.1.0")
    try:
        cat = await mkt.catalog(force=True)
        by = {e["domain"]: e for e in cat["plugins"]}
        assert len(cat["plugins"]) == 2, "la entrada sin domain se descarta"
        assert by["vass_hello"]["installed"] and by["vass_hello"]["update_available"]
        assert not by["otro"]["installed"] and not by["otro"]["update_available"]
    finally:
        mkt.registry.plugins.pop("vass_hello", None)


async def test_catalog_down_is_not_fatal(monkeypatch):
    _cfg(monkeypatch)

    async def boom(url):
        raise RuntimeError("sin red")
    monkeypatch.setattr(mkt, "_fetch", boom)
    cat = await mkt.catalog(force=True)
    assert not cat["ok"] and "sin red" in cat["error"]


async def test_catalog_disabled(monkeypatch):
    monkeypatch.setattr(mkt, "config", lambda: {"enabled": False, "url": "u"})
    cat = await mkt.catalog()
    assert cat["disabled"] and cat["plugins"] == []


async def test_install_pip_failure_surfaces_log(monkeypatch):
    _cfg(monkeypatch)

    async def fake_fetch(url):
        return CAT
    async def bad_pip(*a):
        return False, "ERROR: no existe tal paquete"
    monkeypatch.setattr(mkt, "_fetch", fake_fetch)
    monkeypatch.setattr(mkt, "_pip", bad_pip)
    with pytest.raises(RuntimeError, match="no existe tal paquete"):
        await mkt.install("vass_hello")


async def test_install_success_rescans(monkeypatch):
    _cfg(monkeypatch)
    seen = []

    async def fake_fetch(url):
        return CAT
    async def ok_pip(*a):
        seen.append(a)
        return True, "Successfully installed"
    async def fake_rescan():
        return ["vass_hello"]
    monkeypatch.setattr(mkt, "_fetch", fake_fetch)
    monkeypatch.setattr(mkt, "_pip", ok_pip)
    monkeypatch.setattr(mkt.registry, "rescan", fake_rescan)
    monkeypatch.setattr(mkt, "_record_install", lambda pid, e: None)
    r = await mkt.install("vass_hello")
    assert r["installed"] == "vass_hello" and r["loaded"]
    assert seen == [("install", "git+x")]


async def test_install_surfaces_rejected_icon(monkeypatch):
    # a plugin whose icon breaks the policy still installs (neutral glyph) but
    # the reason rides in the response so the UI can tell it, not hide it.
    from vass.plugins import PluginInfo, State
    _cfg(monkeypatch)

    async def fake_fetch(url):
        return CAT
    async def ok_pip(*a):
        return True, "ok"
    async def fake_rescan():
        info = PluginInfo(id="vass_hello", state=State.OK)
        info.manifest = {"icon": "icon.png"}
        info.icon_error = "the icon must be square (got 300×100)"
        mkt.registry.plugins["vass_hello"] = info
        return ["vass_hello"]
    monkeypatch.setattr(mkt, "_fetch", fake_fetch)
    monkeypatch.setattr(mkt, "_pip", ok_pip)
    monkeypatch.setattr(mkt.registry, "rescan", fake_rescan)
    monkeypatch.setattr(mkt, "_record_install", lambda pid, e: None)
    r = await mkt.install("vass_hello")
    assert r["plugin"]["icon"] == ""
    assert "square" in r["plugin"]["icon_error"]
    mkt.registry.plugins.pop("vass_hello", None)


async def test_install_domain_desconocido(monkeypatch):
    _cfg(monkeypatch)

    async def fake_fetch(url):
        return CAT
    monkeypatch.setattr(mkt, "_fetch", fake_fetch)
    with pytest.raises(LookupError):
        await mkt.install("no-esta")


def test_config_roundtrip():
    from vass.db import init_db
    init_db()
    cfg = mkt.set_config({"url": "http://otro/catalog.json", "enabled": False})
    assert cfg["url"] == "http://otro/catalog.json" and cfg["enabled"] is False
    # url vacía vuelve al catálogo oficial
    cfg = mkt.set_config({"url": "", "enabled": True})
    assert cfg["url"] == mkt.DEFAULT_URL and cfg["enabled"] is True
