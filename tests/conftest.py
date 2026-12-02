import os
import tempfile

# vass/config lee el entorno al importarse: hay que fijarlo ANTES de tocar nada
os.environ.setdefault("VASS_DATA_DIR", tempfile.mkdtemp(prefix="vass-test-data-"))
os.environ.setdefault("SUBCACHE", tempfile.mkdtemp(prefix="vass-test-cache-"))
