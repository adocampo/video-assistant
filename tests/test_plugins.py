"""El contrato del sistema de plugins: un plugin roto añade cero disfunción."""
import asyncio

import pytest
from fastapi import APIRouter

from vass import plugins as P


class GoodProvider:
    id = "good"
    title = "Bueno"

    def __init__(self):
        self.calls = 0

    async def search(self, query, limit):
        self.calls += 1
        return [{"ref": f"{query}-1", "title": f"Resultado de {query}"}]

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}


class ExplodingProvider:
    id = "boom"
    title = "Roto"

    def __init__(self):
        self.calls = 0

    async def search(self, query, limit):
        self.calls += 1
        raise RuntimeError("el plugin revienta")

    async def resolve(self, ref):
        raise RuntimeError("no existe")


class HangingProvider:
    id = "hang"
    title = "Colgado"

    async def search(self, query, limit):
        await asyncio.sleep(3600)

    async def resolve(self, ref):
        await asyncio.sleep(3600)


def make_registry(monkeypatch, **plugins):
    """Registry con plugins inyectados a mano (sin entry-points)."""
    monkeypatch.setattr(P, "COOLDOWN", 0.05)
    reg = P.Registry()
    reg._app = None  # aquí no registramos routers
    for pid in plugins:
        reg.plugins[pid] = P.PluginInfo(id=pid)
    return reg


def register_provider(reg, pid, provider, timeout=1.0):
    reg.add_provider(pid, provider, timeout)


# ---- carga: un plugin roto no impide arrancar ---------------------------

def test_import_fail_isolated(monkeypatch):
    reg = P.Registry()

    def broken():
        raise ImportError("falta una dep del plugin")

    def fine():
        import types
        m = types.ModuleType("fine")
        m.register = lambda api: None
        return m

    monkeypatch.setattr(reg, "_discover",
                        lambda: [("broken", broken, ""), ("fine", fine, "")])
    asyncio.run(reg.load(app=None))
    assert reg.plugins["broken"].state is P.State.FAILED
    assert reg.plugins["fine"].state is P.State.OK
    assert "falta una dep" in reg.plugins["broken"].error


def test_register_fail_isolated(monkeypatch):
    reg = P.Registry()

    def bad():
        import types
        m = types.ModuleType("bad")

        def register(api):
            raise ValueError("config inválida en register")
        m.register = register
        return m

    monkeypatch.setattr(reg, "_discover", lambda: [("bad", bad, "")])
    asyncio.run(reg.load(app=None))
    assert reg.plugins["bad"].state is P.State.FAILED
    assert "config inválida" in reg.plugins["bad"].error


# ---- fan-out: el que revienta aporta 0 resultados, no un 500 -------------

async def test_search_fanout_survives_explode(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    good, boom = GoodProvider(), ExplodingProvider()
    register_provider(reg, "p1", good)
    register_provider(reg, "p2", boom)
    results = await reg.search_all("dune")
    by = {r["provider"]: r for r in results}
    assert by["good"]["items"], "el bueno tiene que aportar resultados"
    assert by["boom"]["items"] == [] and "error" in by["boom"]


async def test_search_timeout_isolated(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    good, hang = GoodProvider(), HangingProvider()
    register_provider(reg, "p1", good)
    register_provider(reg, "p2", hang, timeout=0.05)
    results = await reg.search_all("dune", limit=5)
    by = {r["provider"]: r for r in results}
    assert by["good"]["items"]
    assert by["hang"]["items"] == [] and "error" in by["hang"]


# ---- circuit breaker ------------------------------------------------------

async def test_circuit_breaker_trips_and_skips(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    boom = ExplodingProvider()
    register_provider(reg, "p1", boom)
    monkeypatch.setattr(P, "FAIL_THRESHOLD", 3)
    for _ in range(3):
        await reg.search_all("x")
    info = reg.plugins["p1"]
    assert info.state is P.State.FAILED
    calls_at_trip = boom.calls
    # dentro del cooldown ni se le llama
    await reg.search_all("x")
    assert boom.calls == calls_at_trip


async def test_half_open_recovers(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    monkeypatch.setattr(P, "FAIL_THRESHOLD", 2)
    boom = ExplodingProvider()
    register_provider(reg, "p1", boom)
    for _ in range(2):
        await reg.search_all("x")
    assert reg.plugins["p1"].state is P.State.FAILED
    # tras el cooldown (0.05 s), un search que va bien lo devuelve al servicio
    await asyncio.sleep(0.06)
    reg.plugins["p1"].reg.providers.pop("boom")
    good = GoodProvider()
    register_provider(reg, "p1", good)
    results = await reg.search_all("x")
    assert results[0]["items"]
    assert reg.plugins["p1"].state is P.State.OK


async def test_half_open_failed_sends_back_to_jail(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    monkeypatch.setattr(P, "FAIL_THRESHOLD", 2)
    register_provider(reg, "p1", ExplodingProvider())
    for _ in range(2):
        await reg.search_all("x")
    await asyncio.sleep(0.06)
    await reg.search_all("x")  # intento half-open: vuelve a fallar
    assert reg.plugins["p1"].state is P.State.FAILED


# ---- ciclo de vida ----------------------------------------------------------

async def test_startup_hook_failure_degrades_only(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)

    async def bad_hook():
        raise RuntimeError("el background no arranca")

    reg.add_hook("p1", "startup", bad_hook)
    await reg.startup()  # no debe propagar
    assert reg.plugins["p1"].state is P.State.DEGRADED


async def test_sync_and_async_hooks_run(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    seen = []
    reg.add_hook("p1", "startup", lambda: seen.append("sync"))

    async def ahook():
        seen.append("async")
    reg.add_hook("p1", "startup", ahook)
    reg.add_hook("p1", "shutdown", lambda: seen.append("bye"))
    await reg.startup()
    await reg.shutdown()
    assert seen == ["sync", "async", "bye"]


# ---- control manual y duplicados -------------------------------------------

async def test_disable_skips_calls(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    good = GoodProvider()
    register_provider(reg, "p1", good)
    reg.set_enabled("p1", False)
    results = await reg.search_all("x")
    assert results[0]["items"] == [] and good.calls == 0
    reg.set_enabled("p1", True)
    results = await reg.search_all("x")
    assert results[0]["items"] and good.calls == 1


def test_duplicate_provider_rejected(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    reg.add_provider("p1", GoodProvider(), 1.0)
    with pytest.raises(ValueError):
        reg.add_provider("p2", GoodProvider(), 1.0)


async def test_resolve_unknown_provider(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    with pytest.raises(LookupError):
        await reg.resolve("no-existe", "ref")
    # proveedor que existe pero revienta: la guarda lo convierte en LookupError
    register_provider(reg, "p1", ExplodingProvider())
    with pytest.raises(LookupError):
        await reg.resolve("boom", "ref")


async def test_resolve_goes_through_guard(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    register_provider(reg, "p1", GoodProvider())
    r = await reg.resolve("good", "abc")
    assert r["url"] == "mpv:abc"


# ---- manifest al estilo Music Assistant ------------------------------------

def test_manifest_read_from_package(tmp_path, monkeypatch):
    pkg = tmp_path / "mip"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("def register(api): pass\n")
    (pkg / "manifest.json").write_text(
        '{"domain": "mip", "name": "Mi Plugin", "version": "9.9.9",'
        ' "description": "d", "provides": ["search"], "stage": "beta"}')
    assert P._read_manifest(
        type("M", (), {"__file__": str(pkg / "__init__.py")})()).get("name") \
        == "Mi Plugin"


def test_manifest_bad_json_ignored(tmp_path):
    pkg = tmp_path / "mip2"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "manifest.json").write_text("{no es json")
    m = P._read_manifest(
        type("M", (), {"__file__": str(pkg / "__init__.py")})())
    assert m == {}


def test_manifest_version_wins(monkeypatch):
    import types
    reg = P.Registry()
    m = types.ModuleType("con_manifest")
    m.__version__ = "0.0.1"
    m.__file__ = "/nonexistent/con_manifest/__init__.py"
    m.register = lambda api: None
    monkeypatch.setattr(P, "_read_manifest",
                        lambda mod: {"version": "1.2.3", "name": "N"})
    monkeypatch.setattr(reg, "_discover",
                        lambda: [("cm", lambda: m, "")])
    asyncio.run(reg.load(app=None))
    assert reg.plugins["cm"].version == "1.2.3"
    assert reg.plugins["cm"].public()["name"] == "N"


# ---- routers de plugin antes del catch-all de la SPA ------------------------

def test_plugin_router_lands_before_spa_catchall():
    """El catch-all de la SPA no debe comerse las rutas del plugin."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return "spa"

    app.state.plugin_slot = len(app.router.routes) - 1  # antes del catch-all
    reg = P.Registry()
    reg._app = app
    reg.plugins["p1"] = P.PluginInfo(id="p1")
    inner = APIRouter(prefix="/api/x-demo")

    @inner.get("/ping")
    def ping():
        return {"pong": True}

    reg.add_router("p1", inner)
    client = TestClient(app)
    assert client.get("/api/x-demo/ping").json() == {"pong": True}
    assert client.get("/cualquier-pagina-spa").json() == "spa"


# ---- navegación: proveedores que se dejan navegar (fuente más en Browse) --

class BrowsableProvider(GoodProvider):
    id = "grid"
    media = "movie"

    async def browse(self, query, limit):
        return [{"ref": f"g-{i}", "title": f"Ítem {i}"}
                for i in range(min(limit, 3))]


class ExplodingBrowser(ExplodingProvider):
    id = "boomgrid"

    async def browse(self, query, limit):
        raise RuntimeError("el browse revienta")


def test_browsable_only_lists_providers_with_browse(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    register_provider(reg, "p1", BrowsableProvider())
    register_provider(reg, "p2", GoodProvider())
    out = reg.browsable()
    assert out[0]["id"] == "grid" and out[0]["media"] == "movie"
    assert out[0]["plugin_id"] == "p1" and out[0]["detail"] is False
    assert [b["id"] for b in out] == ["grid"]


def test_browsable_skips_dead_plugins(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    register_provider(reg, "p1", BrowsableProvider())
    reg.plugins["p1"].state = P.State.FAILED
    assert reg.browsable() == []


@pytest.mark.asyncio
async def test_browse_roundtrip_and_errors(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    register_provider(reg, "p1", BrowsableProvider())
    register_provider(reg, "p2", ExplodingBrowser())
    items = await reg.browse("grid", None, 5)
    assert [i["ref"] for i in items] == ["g-0", "g-1", "g-2"]
    with pytest.raises(LookupError):          # proveedor inexistente
        await reg.browse("nope", None, 5)
    with pytest.raises(LookupError):          # existe pero no se deja navegar
        await reg.browse("good", None, 5)
    with pytest.raises(LookupError):          # revienta: LookupError, no boom
        await reg.browse("boomgrid", None, 5)


# ---- paginación del browse: offset en el contrato (opcional) ---------------

class PagedBrowser(BrowsableProvider):
    id = "paged"

    async def browse(self, query, limit, offset=0):
        return [{"ref": f"p-{i}", "title": f"Ítem {i}"}
                for i in range(offset, min(offset + limit, 7))]


@pytest.mark.asyncio
async def test_browse_offset_passthrough_and_legacy(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    register_provider(reg, "p1", PagedBrowser())
    register_provider(reg, "p2", BrowsableProvider())   # viejo: sin offset
    assert reg.browse_pages("paged") and not reg.browse_pages("grid")
    assert [i["ref"] for i in await reg.browse("paged", None, 5)] == \
        ["p-0", "p-1", "p-2", "p-3", "p-4"]
    assert [i["ref"] for i in await reg.browse("paged", None, 5, 5)] == \
        ["p-5", "p-6"]                                # última página, corta
    assert await reg.browse("paged", None, 5, 7) == []  # ya no hay más
    # el viejo sin offset: primera página siempre, y nada más allá
    assert [i["ref"] for i in await reg.browse("grid", None, 5)] == \
        ["g-0", "g-1", "g-2"]
    assert await reg.browse("grid", None, 5, 3) == []


# ---- relay de plugins: el token ES la credencial --------------------------

def test_plugin_token_store_roundtrip_and_cap():
    from vass import playback as PB
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://x/stream.m3u8", {"User-Agent": "UA"})
    ent = PB.plugin_relay(tok)
    assert ent["url"] == "https://x/stream.m3u8"
    assert ent["headers"] == {"User-Agent": "UA"}
    assert PB.plugin_relay("inexistente") is None
    for _ in range(PB._PLUGIN_MAX + 5):       # la capta: el más viejo cae
        PB._plugin_token("https://x/otro", {})
    assert PB.plugin_relay(tok) is None
    PB._plugin_tokens.clear()


def test_plugin_relay_head_probe():
    """MA y los DLNA sondan con HEAD antes de jugar nada: el relay debe
    responder 200 con su MIME (con un 405 no llegan a pedir la URL y el
    aparato se queda mudo sin dejar rastro en el log)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from vass import playback as PB
    from vass.routers import playback as PR

    app = FastAPI()
    app.include_router(PR.router)
    PB._plugin_tokens.clear()
    tok = PB._plugin_token("https://x/stream.m3u8", {})
    tok2 = PB._plugin_token("https://x/podcast.mp3", {})
    c = TestClient(app)
    r = c.head(f"/play/plugin/{tok}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.apple")
    assert c.head(f"/play/plugin/{tok2}").headers["content-type"] == "audio/mpeg"
    assert c.head("/play/plugin/noexiste").status_code == 404
    PB._plugin_tokens.clear()

# ---- ficha: proveedores con detail() ---------------------------------------

class DetailProvider(BrowsableProvider):
    id = "gridficha"

    async def detail(self, ref):
        return {"ref": ref, "title": "Ficha", "audio": [{"language": "es"}]}


@pytest.mark.asyncio
async def test_detail_roundtrip_and_errors(monkeypatch):
    reg = make_registry(monkeypatch, p1=None, p2=None)
    register_provider(reg, "p1", DetailProvider())
    register_provider(reg, "p2", GoodProvider())
    d = await reg.detail("gridficha", "g-0")
    assert d["title"] == "Ficha" and d["audio"][0]["language"] == "es"
    assert reg.browsable()[0]["detail"] is True
    with pytest.raises(LookupError):          # proveedor sin ficha
        await reg.detail("good", "x")
    with pytest.raises(LookupError):          # inexistente
        await reg.detail("nope", "x")


# ---- interruptor por proveedor (la ficha de fuente lo expone) --------------

@pytest.mark.asyncio
async def test_provider_switch_hides_it_everywhere(monkeypatch):
    reg = make_registry(monkeypatch, p1=None)
    register_provider(reg, "p1", BrowsableProvider())
    assert [b["id"] for b in reg.browsable()] == ["grid"]
    reg.set_provider_enabled("grid", False)
    try:
        assert reg.browsable() == []
        with pytest.raises(LookupError):
            await reg.browse("grid", None, 5)
        with pytest.raises(LookupError):
            await reg.resolve("grid", "g-0")
        groups = await reg.search_all("algo", 5)
        assert all(g["provider"] != "grid" for g in groups)
        st = next(p for p in reg.status() if p["id"] == "p1")
        det = next(d for d in st["providers_detail"] if d["id"] == "grid")
        assert det["enabled"] is False and det["browsable"] is True
    finally:
        reg.set_provider_enabled("grid", True)
    assert [b["id"] for b in reg.browsable()] == ["grid"]


# ---- relay del master: pistas forzadas y «sin subtítulos» explícito --------

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",LANGUAGE="es",NAME="Esp",DEFAULT=YES,AUTOSELECT=YES
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",LANGUAGE="qaa",NAME="VO"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",LANGUAGE="es",NAME="ES",DEFAULT=YES,AUTOSELECT=YES
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",LANGUAGE="en",NAME="EN",DEFAULT=NO
#EXT-X-STREAM-INF:BANDWIDTH=1,AUDIO="a",SUBTITLES="s"
master.m3u8
"""


def _lines(out, typ):
    return [ln for ln in out.splitlines() if f"TYPE={typ}" in ln]


def test_hls_rewrite_forces_track_choice():
    from vass.routers.playback import _rewrite_hls
    out = _rewrite_hls(MASTER, "https://x.example/v/", "tok", {"audio": 1})
    aud = _lines(out, "AUDIO")
    assert "DEFAULT=NO,AUTOSELECT=NO" in aud[0]        # la que no se pidió
    assert "DEFAULT=YES,AUTOSELECT=YES" in aud[1]      # la pedida (no la declaraba)
    subs = _lines(out, "SUBTITLES")
    assert "DEFAULT=YES" in subs[0]                    # sin selección: intacta
    assert "/play/plugin/tok/seg.m3u8?u=" in out            # y todo URI va por relay


def test_hls_rewrite_subtitles_off_is_explicit():
    # RTVE marca el grupo es como DEFAULT=YES: con subs «none» hay que
    # apagarlo en la lista que servimos o el reproductor lo enciende solo
    from vass.routers.playback import _rewrite_hls
    out = _rewrite_hls(MASTER, "https://x.example/v/", "tok", {"subs": "none"})
    for ln in _lines(out, "SUBTITLES"):
        assert "DEFAULT=YES" not in ln and "AUTOSELECT=YES" not in ln
    assert "DEFAULT=YES" in _lines(out, "AUDIO")[0]    # el audio no se toca


def test_hls_rewrite_without_token_touches_nothing():
    from vass.routers.playback import _rewrite_hls
    out = _rewrite_hls(MASTER, "https://x.example/v/", "tok")
    assert "DEFAULT=YES" in _lines(out, "SUBTITLES")[0]


# ---- techo5: MP4 por copia en vez de HLS -----------------------------------

@pytest.mark.asyncio
async def test_techo5_gets_mp4_remux_url(monkeypatch):
    from types import SimpleNamespace
    from vass import playback as PB
    from vass.plugins import registry

    async def fake_resolve(provider, ref):
        return {"url": "https://x/master.m3u8", "headers": {}}
    monkeypatch.setattr(registry, "resolve", fake_resolve)
    tgt = {"provider": "p", "ref": "r"}
    r = await PB._resolve_plugin(None, tgt, SimpleNamespace(kind="techo5"))
    assert r["url"].endswith("/mp4")
    # el Portal oficial (flag portal) es Android: come HLS nativo, nada de remux
    r = await PB._resolve_plugin(None, tgt, SimpleNamespace(
        kind="techo5", config_json='{"portal": true}'))
    assert "?fmt=m3u8" in r["url"] and "/mp4" not in r["url"]
    r = await PB._resolve_plugin(None, tgt, SimpleNamespace(kind="browser"))
    assert "?fmt=m3u8" in r["url"] and "/mp4" not in r["url"]

    async def fake_mp3(provider, ref):
        return {"url": "https://x/podcast.mp3", "headers": {}}
    monkeypatch.setattr(registry, "resolve", fake_mp3)
    r = await PB._resolve_plugin(None, tgt, SimpleNamespace(kind="techo5"))
    assert "/mp4" not in r["url"] and "fmt" not in r["url"]   # mp3: relay tal cual


# ---- the plugin's own square icon (manifest `icon`) --------------------------

def _png(w: int, h: int) -> bytes:
    """A real (tiny) PNG of the given size: the icon policy reads the header,
    so the fixtures can't be fake bytes anymore."""
    import struct, zlib
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _icon_client(reg):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from vass.auth import require_user
    from vass.routers import plugins as PR

    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: None
    return TestClient(app)


def test_plugin_icon_served_from_the_package(tmp_path, monkeypatch):
    # owner: plugin cards wear the plugin's own square icon, not the generic
    # puzzle. The manifest names a file inside the package; the endpoint
    # serves it, and a manifest that tries to escape the package gets a 404.
    from vass.routers import plugins as PR

    reg = P.Registry()
    info = P.PluginInfo(id="pretty")
    art = _png(240, 240)
    (tmp_path / "icon.png").write_bytes(art)
    info.manifest = {"icon": "icon.png"}
    info.dir = str(tmp_path)
    info.icon_error = P.icon_problem(info.dir, "icon.png")   # as _load_one does
    reg.plugins["pretty"] = info
    monkeypatch.setattr(PR, "registry", reg)

    c = _icon_client(reg)
    assert info.public()["icon"] == "/api/plugins/pretty/icon"
    r = c.get("/api/plugins/pretty/icon")
    assert r.status_code == 200 and r.content == art
    assert c.get("/api/plugins/nobody/icon").status_code == 404
    info.manifest = {"icon": "../../etc/passwd"}      # path escape: refused
    info.icon_error = P.icon_problem(info.dir, "../../etc/passwd")
    assert info.public()["icon"] == ""
    assert c.get("/api/plugins/pretty/icon").status_code == 404
    info.manifest = {}                                 # no icon: no URL
    assert info.public()["icon"] == ""


def test_icon_policy_square_png_only(tmp_path):
    # the installer owns the icon policy: ONE square PNG at an allowed size
    # (the core scales it to every size it uses); anything else is rejected
    # with a clear reason and the plugin rides the neutral glyph.
    good = tmp_path / "good.png"; good.write_bytes(_png(240, 240))
    big = tmp_path / "big.png"; big.write_bytes(_png(512, 512))
    wide = tmp_path / "wide.png"; wide.write_bytes(_png(300, 100))
    small = tmp_path / "small.png"; small.write_bytes(_png(128, 128))
    jpeg = tmp_path / "jpeg.png"; jpeg.write_bytes(b"\xff\xd8\xff" + b"j" * 40)
    d = str(tmp_path)
    assert P.icon_problem(d, "good.png") == ""
    assert P.icon_problem(d, "big.png") == ""
    assert "square" in P.icon_problem(d, "wide.png")
    assert "240" in P.icon_problem(d, "small.png")
    assert "PNG" in P.icon_problem(d, "jpeg.png")
    assert "package" in P.icon_problem(d, "nope.png")
    assert "escape" in P.icon_problem(d, "../out.png")


def test_rejected_icon_leaves_the_plugin_alive(tmp_path, monkeypatch):
    # a bad icon is the icon's problem, not the plugin's: public() reports no
    # icon (neutral glyph) plus the reason, and the endpoint answers 404.
    from vass.routers import plugins as PR

    reg = P.Registry()
    info = P.PluginInfo(id="boxy")
    (tmp_path / "icon.png").write_bytes(_png(300, 100))
    info.manifest = {"icon": "icon.png"}
    info.dir = str(tmp_path)
    info.icon_error = P.icon_problem(info.dir, "icon.png")
    reg.plugins["boxy"] = info
    monkeypatch.setattr(PR, "registry", reg)

    c = _icon_client(reg)
    pub = info.public()
    assert pub["icon"] == "" and "square" in pub["icon_error"]
    assert c.get("/api/plugins/boxy/icon").status_code == 404
