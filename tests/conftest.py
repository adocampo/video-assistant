import os
import tempfile

# vass/config lee el entorno al importarse: hay que fijarlo ANTES de tocar nada
os.environ.setdefault("VASS_DATA_DIR", tempfile.mkdtemp(prefix="vass-test-data-"))
os.environ.setdefault("SUBCACHE", tempfile.mkdtemp(prefix="vass-test-cache-"))

# The repo-root .env carries the DEPLOYMENT config (VASS_WEBPLAYER_ENABLED=1
# on the owner's box) and vass/config loads it at import — a test run must
# not inherit a production flag. Pin the experimental webplayer off (and its
# origin empty) unless the real environment sets them: same philosophy as
# the data dirs above, where an explicit env still wins. Tests that need
# the flag on monkeypatch config directly.
os.environ.setdefault("VASS_WEBPLAYER_ENABLED", "0")
os.environ.setdefault("VASS_WEBPLAYER_ORIGIN", "")

import pytest


@pytest.fixture(scope="session", autouse=True)
def _db():
    """El registry guarda preferencias (proveedores apagados) en el KV: con la
    BD de test en pie, todos los tests la ven."""
    from vass.db import init_db
    init_db()
