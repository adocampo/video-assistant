"""Cliente Overseerr/Seerr: el botón «pedir» de las fichas TMDB.

Seerr es un tenedor de Overseerr y habla la misma API: cabecera X-Api-Key,
`GET /api/v1/request/check/{tmdbId}?type=tv` para saber si ya está pedido y
`POST /api/v1/request` para pedirlo (sin `seasons` se pide la serie entera).
Todo bloqueante: llámalo desde un hilo (run_in_threadpool).
"""
import httpx

from . import settings


def configured() -> bool:
    s = settings.current()
    return bool((s.get("seerrUrl") or "").strip()
                and (s.get("seerrApiKey") or "").strip())


def _base() -> tuple[str, str]:
    s = settings.current()
    return (s.get("seerrUrl") or "").strip().rstrip("/"), \
        (s.get("seerrApiKey") or "").strip()


def check(kind: str, tmdb_id: int) -> dict:
    """{requested, available, status} — si la petición ya existe (o la media
    temporada está disponible). Error de red = {requested: False}: mejor el
    botón activo a un botón fantasma bloqueado."""
    base, key = _base()
    try:
        r = httpx.get(f"{base}/api/v1/request/check/{tmdb_id}",
                      params={"type": kind},
                      headers={"X-Api-Key": key}, timeout=10)
        if r.status_code == 404:
            return {"requested": False}
        r.raise_for_status()
        d = (r.json() or {}).get("request") or {}
        # Overseerr: 1 pending, 2 partial, 3 available, 4 failed
        st = d.get("status")
        return {"requested": True, "available": st == 3,
                "partial": st == 2, "status": st,
                "requestedBy": ((d.get("requestedBy") or {}).get("email")
                                or "").split("@")[0]}
    except Exception:
        return {"requested": False}


def request(kind: str, tmdb_id: int) -> dict:
    """Pide la serie/peli entera. Lanza si Seerr responde mal: la vista
    muestra el error tal cual."""
    base, key = _base()
    try:
        r = httpx.post(f"{base}/api/v1/request",
                       json={"mediaType": kind, "tmdbId": tmdb_id},
                       headers={"X-Api-Key": key}, timeout=15)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Seerr no responde ({e.__class__.__name__})")
    if r.status_code >= 400:
        detail = ""
        try:
            e = (r.json() or {}).get("error")
            detail = e if isinstance(e, str) else str(e or r.text[:120])
        except ValueError:
            detail = r.text[:120]
        raise RuntimeError(f"Seerr {r.status_code}: {detail}")
    d = r.json() or {}
    return {"ok": True, "requestId": d.get("media", {}).get("requestId")}
