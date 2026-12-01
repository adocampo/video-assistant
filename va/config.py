"""Configuración por variables de entorno.

Los nombres heredados del transcode-proxy v0.1 (PORT, MAXH, VB, MAX_SESSIONS,
SUBCACHE) se mantienen intactos por compatibilidad con despliegues viejos.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Config local: .env en la raíz del repo, si existe. Así las claves (HA y
# compañía) no dependen del shell que arrancó el servidor: script de dev,
# uvicorn a mano o systemd, siempre se cargan. Las variables de entorno
# reales tienen siempre prioridad sobre el fichero (nada de lo desplegado
# cambia: donde las variables ya vienen puestas, mandan ellas).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# --- transcode (compat v0.1) ---
PORT = int(os.environ.get("PORT", "8098"))
DEF_MAXH = int(os.environ.get("MAXH", "720"))
VB = os.environ.get("VB", "2500k")
MAX_SESSIONS = int(os.environ.get("MAX_SESSIONS", "4"))
CACHE_DIR = os.environ.get("SUBCACHE", "/subcache")

# --- estado del servidor ---
DATA_DIR = Path(os.environ.get("VA_DATA_DIR", "/data/va"))
DB_PATH = Path(os.environ.get("VA_DB_PATH", str(DATA_DIR / "video-assistant.db")))

# --- Home Assistant ---
HA_URL = os.environ.get("VA_HA_URL", "").rstrip("/")
# PAT global con el que VA controla reproductores (call_service). No es el que
# usan los usuarios para loguearse (esos pegan el suyo en el login).
HA_TOKEN = os.environ.get("VA_HA_TOKEN", "")
# ¿Permitir que un PAT de HA válido cree un usuario VA si no existe?
HA_ALLOW_NEW = os.environ.get("VA_HA_ALLOW_NEW", "true").lower() in ("1", "true", "yes")

# --- sesiones ---
SESSION_COOKIE = "va_session"
SESSION_DAYS = int(os.environ.get("VA_SESSION_DAYS", "30"))

# --- reproducción ---
# Base URL con la que los REPRODUCTORES nos ven (si VA no está en la misma
# máquina que ellos). Vacío = se deriva de la URL de la petición.
PUBLIC_URL = os.environ.get("VA_PUBLIC_URL", "").rstrip("/")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    Path(CACHE_DIR).mkdir(parents=True, exist_ok=True)
