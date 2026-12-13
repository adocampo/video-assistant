"""Overseerr/Seerr client: the «request» button on TMDB detail pages.

Seerr is an Overseerr fork and speaks the same API: X-Api-Key header,
`GET /api/v1/request/check/{tmdbId}?type=tv` to know if it's already
requested (with its per-season breakdown) and `POST /api/v1/request` to
request it (without `seasons` it requests the whole series; with them, only
those seasons).
All blocking: call it from a thread (run_in_threadpool).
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
    """{requested, available, status} — whether the request already exists
    (or the media is available per season) — and, for series, the per-season
    breakdown: `seasons: {n: {status, available}}` and `whole: true` when the
    whole series was requested (no breakdown). Network error =
    {requested: False}: better an active button than a blocked ghost button."""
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
                # request without season breakdown = the whole series
                "whole": kind == "tv" and not seasons,
                "seasons": seasons,
                "requestedBy": ((d.get("requestedBy") or {}).get("email")
                                or "").split("@")[0]}
    except Exception:
        return {"requested": False}


def request(kind: str, tmdb_id: int,
            seasons: list[int] | None = None) -> dict:
    """Requests the whole series/movie, or only the given seasons (series).
    Raises if Seerr answers badly: the view shows the error verbatim."""
    base, key = _base()
    body: dict = {"mediaType": kind, "tmdbId": tmdb_id}
    if kind == "tv" and seasons:
        body["seasons"] = [{"seasonNumber": int(n)} for n in seasons]
    try:
        r = httpx.post(f"{base}/api/v1/request",
                       json=body,
                       headers={"X-Api-Key": key}, timeout=15)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Seerr not responding ({e.__class__.__name__})")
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
