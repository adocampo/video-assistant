"""Configuration via environment variables.

Names inherited from transcode-proxy v0.1 (PORT, MAXH, VB, MAX_SESSIONS,
SUBCACHE) are kept as-is for compatibility with old deployments.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Local config: .env at the repo root, if it exists. That way the keys (HA and
# company) don't depend on the shell that started the server: dev script,
# manual uvicorn or systemd, they always get loaded. Real environment
# variables always take precedence over the file (nothing deployed changes:
# where variables are already set, they win).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# --- transcode (v0.1 compat) ---
PORT = int(os.environ.get("PORT", "8098"))
DEF_MAXH = int(os.environ.get("MAXH", "720"))
VB = os.environ.get("VB", "2500k")
MAX_SESSIONS = int(os.environ.get("MAX_SESSIONS", "4"))
CACHE_DIR = os.environ.get("SUBCACHE", "/subcache")

# --- server state ---
DATA_DIR = Path(os.environ.get("VASS_DATA_DIR", "/data/vass"))
DB_PATH = Path(os.environ.get("VASS_DB_PATH", str(DATA_DIR / "video-assistant.db")))

# --- Home Assistant ---
HA_URL = os.environ.get("VASS_HA_URL", "").rstrip("/")
# Global PAT VASS uses to control players (call_service). Not the one users
# use to log in (they paste their own at the login).
HA_TOKEN = os.environ.get("VASS_HA_TOKEN", "")
# Allow a valid HA PAT to create a VASS user if it doesn't exist?
HA_ALLOW_NEW = os.environ.get("VASS_HA_ALLOW_NEW", "true").lower() in ("1", "true", "yes")

# experimental: the lightweight web player page (/player/*) for the TECHO5
# Echo Show bench (see COORDINATION-techo5-webplayer.md). Off by default:
# the reserved /player routes answer 404 instead of falling into the SPA.
WEBPLAYER_ENABLED = os.environ.get("VASS_WEBPLAYER_ENABLED", "").lower() in ("1", "true", "yes")

# HTTPS origin the Echo opens for webplayer launches (V2): an exact origin
# (scheme, host, port if any, no trailing slash, no path). The launch URL
# is born from here — never from a client-supplied Host, and never from a
# plain-HTTP PUBLIC_URL. Empty falls back to PUBLIC_URL only when that one
# is already HTTPS; a value that isn't a clean HTTPS origin is rejected at
# use time (launches refuse rather than open an untrusted origin).
WEBPLAYER_ORIGIN = os.environ.get("VASS_WEBPLAYER_ORIGIN", "").rstrip("/")

# --- sessions ---
SESSION_COOKIE = "vass_session"
SESSION_DAYS = int(os.environ.get("VASS_SESSION_DAYS", "30"))

# --- playback ---
# Base URL players see VASS at (when VASS is not on the same machine as
# them). Empty = derived from the request URL.
PUBLIC_URL = os.environ.get("VASS_PUBLIC_URL", "").rstrip("/")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    Path(CACHE_DIR).mkdir(parents=True, exist_ok=True)
