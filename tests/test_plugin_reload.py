"""El stale-module, muerto: actualizar un plugin desde el marketplace debe
servir el código NUEVO sin reiniciar el servidor.

La evidencia de la lane de va-yt (17-dic): pip instala 0.8.1 y el log dice
0.8.1 (el manifiesto sale fresco del disco), pero sys.modules conserva el
módulo de 0.8.0 y ep.load() lo reutiliza — memoria y disco divergen hasta el
reinicio. El ciclo drop→rescan tiene que purgar de sys.modules los módulos
del plugin (SOLO los de su dist: yt_dlp y las deps compartidas sobreviven) y
re-importar el entry point desde disco.
"""
import asyncio
import importlib
import importlib.metadata
import os
import shutil
import sys
import types
from pathlib import Path

import pytest

from vass import plugins as P

_real_entry_points = importlib.metadata.entry_points


def _write_dist(root: Path, version: str, marker: str) -> None:
    """La dist «instalada por pip»: paquete + dist-info con entry-point.

    v2 se escribe sobre la misma ruta de importación (lo que hace pip
    --upgrade) y con mtime explícito: la caché de bytecode valida por
    mtime+tamaño y el test no puede depender de que el reloj avance."""
    pkg = root / "va_demo"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(f'''"""Demo plugin v{version}."""
__version__ = "{version}"
MARKER = "{marker}"
import demo_dep  # tercero: comparte proceso, NO la dist del plugin
from . import sub


class _Prov:
    id = "demo"
    title = "Demo"

    async def search(self, query, limit):
        return [{{"ref": "r", "title": MARKER + sub.SUB}}]

    async def resolve(self, ref):
        return {{"url": MARKER}}


def register(api):
    api.add_provider(_Prov())
''')
    sub = pkg / "sub"
    sub.mkdir(exist_ok=True)
    (sub / "__init__.py").write_text(f'SUB = "-{marker}"\n')
    t = 1_700_000_000 + int(version.split(".")[0]) * 1000
    for f in (pkg / "__init__.py", sub / "__init__.py"):
        os.utime(f, (t, t))
    for old in root.glob("va_demo-*.dist-info"):
        shutil.rmtree(old)
    di = root / f"va_demo-{version}.dist-info"
    di.mkdir()
    (di / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: va-demo\nVersion: {version}\n")
    (di / "entry_points.txt").write_text("[vass.plugins]\nva-demo = va_demo\n")
    (di / "top_level.txt").write_text("va_demo\n")


@pytest.fixture
def demo_env(tmp_path, monkeypatch):
    """Un sys.path con la dist del plugin y una dep tercera con dist propia
    (la yt_dlp de este test), y una descubrimiento que SOLO ve al plugin
    falso: los plugins reales del venv no tienen por qué importarse aquí."""
    root = tmp_path / "site"
    root.mkdir()
    dep = root / "demo_dep"
    dep.mkdir()
    (dep / "__init__.py").write_text("VALUE = 'dep'\n")
    di = root / "demo_dep-1.0.dist-info"
    di.mkdir()
    (di / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: demo-dep\nVersion: 1.0\n")
    (di / "top_level.txt").write_text("demo_dep\n")
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setattr(
        importlib.metadata, "entry_points",
        lambda group=None: [ep for ep in _real_entry_points(group=group)
                            if ep.name == "va-demo"])
    importlib.invalidate_caches()
    yield root
    for name in [n for n in sys.modules
                 if n.split(".")[0] in ("va_demo", "va_demo_extra", "demo_dep")]:
        sys.modules.pop(name, None)


def _title(reg):
    return asyncio.run(reg.search_all("x"))[0]["items"][0]["title"]


def test_update_from_disk_serves_the_new_code(demo_env):
    """Instalar v1, importar, 'actualizar' a v2 en disco: registrar debe dar
    el código de v2 — sin reiniciar."""
    reg = P.Registry()
    _write_dist(demo_env, "1.0", "v1")
    asyncio.run(reg.load(app=None))
    assert reg.plugins["va-demo"].version == "1.0"
    assert _title(reg) == "v1-v1"                  # código de v1 en memoria
    assert "va_demo" in sys.modules and "va_demo.sub" in sys.modules

    _write_dist(demo_env, "2.0", "v2")            # el pip --upgrade del marketplace
    asyncio.run(reg.drop("va-demo"))
    asyncio.run(reg.rescan())

    info = reg.plugins["va-demo"]
    assert info.state is P.State.OK
    assert info.version == "2.0"
    assert _title(reg) == "v2-v2"                 # el código servido es el de v2
    # la purga solo tocó la dist del plugin: la dep tercera (el caso yt_dlp)
    # sigue en memoria, intacta, para el resto del proceso
    assert "demo_dep" in sys.modules


def test_drop_purges_only_the_plugins_own_modules(demo_env):
    """La purga es por dist, no por nombre: un módulo que solo comparte el
    prefijo con el plugin (o una dep) no se toca."""
    reg = P.Registry()
    _write_dist(demo_env, "1.0", "v1")
    asyncio.run(reg.load(app=None))
    lookalike = types.ModuleType("va_demo_extra")   # mismo prefijo, otra dist
    sys.modules["va_demo_extra"] = lookalike

    asyncio.run(reg.drop("va-demo"))

    assert "va_demo" not in sys.modules            # el suyo y sus submódulos…
    assert "va_demo.sub" not in sys.modules        # …purgados
    assert "demo_dep" in sys.modules               # la dep compartida: vive
    assert sys.modules.get("va_demo_extra") is lookalike  # el clon de nombre: vive


def test_failed_load_still_knows_its_modules(demo_env):
    """Un plugin que revienta en register deja el módulo en sys.modules: el
    info FAILED debe conocer sus nombres para que el drop de la actualización
    lo purgue igual."""
    reg = P.Registry()
    _write_dist(demo_env, "1.0", "v1")
    (demo_env / "va_demo" / "__init__.py").write_text(
        '__version__ = "1.0"\nimport demo_dep\ndef register(api):\n    raise ValueError("roto")\n')
    asyncio.run(reg.load(app=None))
    assert reg.plugins["va-demo"].state is P.State.FAILED
    assert reg.plugins["va-demo"].modules == ["va_demo"]
    asyncio.run(reg.drop("va-demo"))
    assert "va_demo" not in sys.modules
