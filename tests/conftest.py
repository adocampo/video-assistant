import os
import tempfile

# va/config lee el entorno al importarse: hay que fijarlo ANTES de tocar nada
os.environ.setdefault("VA_DATA_DIR", tempfile.mkdtemp(prefix="va-test-data-"))
os.environ.setdefault("SUBCACHE", tempfile.mkdtemp(prefix="va-test-cache-"))
