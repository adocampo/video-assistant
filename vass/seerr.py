"""Cliente Overseerr/Seerr: el botón «pedir» de las fichas TMDB.

Seerr es un tenedor de Overseerr y habla la misma API: cabecera X-Api-Key,
`GET /api/v1/request/check/{tmdbId}?type=tv` para saber si ya está pedido (con
su parte por temporada) y `POST /api/v1/request` para pedirlo (sin `seasons`
se pide la serie entera; con ellas, solo esas temporadas).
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
    temporada está disponible) — y, en series, el parte por temporada:
    `seasons: {n: {status, available}}` y `whole: true` cuando se pidió la
    serie entera (sin desglose). Error de red = {requested: False}: mejor el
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
        seasons = {}
        for s in (d.get("seasons") or []):
            n = s.get("seasonNumber")
            if n is not None:
                seasons[n] = {"status": s.get("status"),
                              "available": (s.get("available") is True
                                            or s.get("status") == 3)}
        return {"requested": True, "available": st == 3,
                "partial": st == 2, "status": st,
                # petición sin desglose de temporadas = la serie entera
                "whole": kind == "tv" and not seasons,
                "seasons": seasons,
                "requestedBy": ((d.get("requestedBy") or {}).get("email")
                                or "").split("@")[0]}
    except Exception:
        return {"requested": False}


def request(kind: str, tmdb_id: int,
            seasons: list[int] | None = None) -> dict:
    """Pide la serie/peli entera, o solo las temporadas dadas (en series).
    Lanza si Seerr responde mal: la vista muestra el error tal cual."""
    base, key = _base()
    body: dict = {"mediaType": kind, "tmdbId": tmdb_id}
    if kind == "tv" and seasons:
        body["seasons"] = [{"seasonNumber": int(n)} for n in seasons]
    try:
        r = httpx.post(f"{base}/api/v1/request",
                       json=body,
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
