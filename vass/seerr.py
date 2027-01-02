"""Seerr client: the «request» button on the cards you don't have yet.

Seerr is the project Overseerr and Jellyseerr merged into (owner, 2026-12),
and it speaks a newer wire than either parent:

  * `POST /api/v1/request` takes `mediaId` (the TMDB id) where the parents
    took `tmdbId`, and per-season requests are plain numbers (`seasons:
    [2, 3]`) instead of objects;
  * the old `GET /request/check/{tmdbId}` is gone — what the Seerr UI reads
    now is the `mediaInfo` riding on `GET /movie/{tmdbId}` / `GET /tv/{tmdbId}`,
    and the parents serve that too, so one check covers both generations.

The request still tries the new wire first and falls back to the parents'
body on a 400, so an installation that never left Overseerr keeps working.
Media status: 1 unknown, 2 pending, 3 processing, 4 partial, 5 available,
6 deleted. Request status: 1 pending, 2 approved, 3 declined, 4 failed.
All blocking: call it from a thread (run_in_threadpool).
"""
import httpx

from . import settings

# media statuses (MediaStatus in the Seerr source)
_ST_PENDING, _ST_PROCESSING, _ST_PARTIAL, _ST_AVAILABLE = 2, 3, 4, 5
# request statuses that count as «there is a request standing»
_STANDING = (1, 2)


def configured() -> bool:
    s = settings.current()
    return bool((s.get("seerrUrl") or "").strip()
                and (s.get("seerrApiKey") or "").strip())


def _base() -> tuple[str, str]:
    s = settings.current()
    return (s.get("seerrUrl") or "").strip().rstrip("/"), \
        (s.get("seerrApiKey") or "").strip()


def _err_text(r: httpx.Response) -> str:
    """The server's own words, flattened: Seerr answers validation errors as
    {message, errors:[{path, message}]} and the parents as {error}."""
    try:
        d = r.json() or {}
    except ValueError:
        return r.text[:120]
    if isinstance(d.get("message"), str) and d["message"]:
        return d["message"][:160]
    e = d.get("error")
    if isinstance(e, str):
        return e[:160]
    errs = d.get("errors")
    if isinstance(errs, list) and errs:
        m = errs[0].get("message") if isinstance(errs[0], dict) else None
        if m:
            return str(m)[:160]
    return r.text[:120]


def check(kind: str, tmdb_id: int) -> dict:
    """{requested, available, partial, status, whole, seasons, requestedBy}
    — read from the mediaInfo of the title's detail: `requested` when a
    pending/approved request stands (or the media itself is being fetched
    because of one), `available` when it's already in the collection, and
    for series the per-season breakdown (`whole: true` when the whole show
    was requested without a breakdown). Network error = {requested: False}:
    better an active button than a blocked ghost button."""
    base, key = _base()
    path = "movie" if kind == "movie" else "tv"
    try:
        r = httpx.get(f"{base}/api/v1/{path}/{tmdb_id}",
                      headers={"X-Api-Key": key}, timeout=10)
        if r.status_code == 404:
            return {"requested": False}
        r.raise_for_status()
        mi = (r.json() or {}).get("mediaInfo") or {}
        st = mi.get("status")
        standing = [q for q in (mi.get("requests") or [])
                    if q.get("status") in _STANDING]
        seasons: dict[int, dict] = {}
        whole = False
        for q in standing:
            ss = q.get("seasons") or []
            if kind == "tv" and not ss:
                whole = True
            for s in ss:
                n = s.get("seasonNumber")
                if n is not None:
                    seasons[n] = {"status": s.get("status"),
                                  "available": s.get("status") == _ST_AVAILABLE}
        by = ((standing[0].get("requestedBy") or {}).get("email")
              if standing else "") or ""
        return {"requested": bool(standing) or st in (_ST_PENDING, _ST_PROCESSING),
                "available": st == _ST_AVAILABLE,
                "partial": st == _ST_PARTIAL,
                "status": st,
                "whole": kind == "tv" and whole,
                "seasons": seasons,
                "requestedBy": by.split("@")[0]}
    except Exception:
        return {"requested": False}


def request(kind: str, tmdb_id: int,
            seasons: list[int] | None = None,
            episodes: list[dict] | None = None) -> dict:
    """Requests the whole series/movie, only the given seasons (series), or
    single episodes ([{season, episode}]).
    NOTE (2-ene, read from the seerr source): today's MediaRequestBody only
    knows `seasons` — an `episodes` field is ignored and the request silently
    becomes the whole season. The UI therefore never offers episode-level
    requests; this parameter rides on for the day Seerr grows the muscle.
    The Seerr wire speaks episodes per-season: seasons:[s] plus episodes:[n]
    — the episode numbers within that season (the owner's Jellyseerr dies
    500 «reading 'filter'» on any richer shape, 2-ene). So episodes are
    grouped by season and each group rides its own request.
    New wire first (`mediaId`, seasons as numbers); on a 400 the parents'
    body is tried once (`tmdbId`, seasons as objects), so old Overseerr and
    Jellyseerr keep answering. A duplicate (409) is not a failure: the
    request already exists, and that's what the button wanted to know.
    Anything else raises with the server's own words."""
    base, key = _base()
    heads = {"X-Api-Key": key, "Content-Type": "application/json"}
    # episodes grouped by season: {season: [episode numbers]}
    ep_groups: dict[int, list[int]] = {}
    for e in (episodes or []):
        ep_groups.setdefault(int(e["season"]), []).append(int(e["episode"]))
    if ep_groups:
        specs = [([s], nums) for s, nums in ep_groups.items()]
    else:
        if kind == "tv" and not seasons:
            # Some Jellyseerr versions die (500, «reading 'filter'») when the
            # whole series is requested without a season list (owner, 30-dic,
            # The Bridge): hand them the list, read from Seerr's own detail.
            # If the detail can't be read, ride without seasons as before.
            try:
                d = httpx.get(f"{base}/api/v1/tv/{tmdb_id}", headers=heads, timeout=10)
                d.raise_for_status()
                seasons = [s.get("seasonNumber")
                           for s in (d.json() or {}).get("seasons") or []
                           if s.get("seasonNumber") is not None] or None
            except Exception:
                seasons = None
        specs = [(seasons if kind == "tv" else None, None)]
    last: dict = {"ok": True}
    for szn, eps in specs:
        last = _request_one(base, heads, kind, tmdb_id, szn, eps)
    return last


def _request_one(base: str, heads: dict, kind: str, tmdb_id: int,
                 seasons: list[int] | None,
                 episodes: list[int] | None) -> dict:
    """One POST /api/v1/request: seasons as numbers on the new wire, as
    objects on the parents'; episodes (when any) ride as plain numbers
    beside their season."""
    bodies = [
        {"mediaType": kind, "mediaId": tmdb_id,
         **({"seasons": [int(n) for n in seasons]} if kind == "tv" and seasons else {}),
         **({"episodes": [int(n) for n in episodes]} if episodes else {})},
        {"mediaType": kind, "tmdbId": tmdb_id,
         **({"seasons": [{"seasonNumber": int(n)} for n in seasons]}
            if kind == "tv" and seasons else {}),
         **({"episodes": [int(n) for n in episodes]} if episodes else {})},
    ]
    last_err = ""
    for i, body in enumerate(bodies):
        try:
            r = httpx.post(f"{base}/api/v1/request", json=body,
                           headers=heads, timeout=15)
        except httpx.HTTPError as e:
            raise RuntimeError(f"Seerr not responding ({e.__class__.__name__})")
        if r.status_code == 409:
            return {"ok": True, "already": True}
        if r.status_code < 400:
            d = r.json() or {}
            return {"ok": True, "requestId": d.get("id")
                    or d.get("media", {}).get("requestId")}
        last_err = f"Seerr {r.status_code}: {_err_text(r)}"
        # only a validation complaint about the body deserves the retry
        if r.status_code != 400 or i == len(bodies) - 1:
            break
    raise RuntimeError(last_err or "Seerr refused the request")
