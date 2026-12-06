import os
import tempfile

# vass/config lee el entorno al importarse: hay que fijarlo ANTES de tocar nada
os.environ.setdefault("VASS_DATA_DIR", tempfile.mkdtemp(prefix="vass-test-data-"))
os.environ.setdefault("SUBCACHE", tempfile.mkdtemp(prefix="vass-test-cache-"))

import pytest


@pytest.fixture(scope="session", autouse=True)
def _db():
    """El registry guarda preferencias (proveedores apagados) en el KV: con la
    BD de test en pie, todos los tests la ven."""
    from vass.db import init_db
    init_db()
