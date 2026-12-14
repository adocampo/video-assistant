"""Dispatcharr client (IPTV): JWT + channels + groups + logos + streams.

API verified against the official docs (_autodocs): auth POST /api/accounts/token/
{username,password} → {access}; channels GET /api/channels/channels/ paginated;
logos GET /api/channels/logos/{id}/image/; channel streams
GET /api/channels/channels/{id}/streams/; own proxy
GET /stream/channel/{id}/master.m3u8.
"""
import asyncio
import time

import httpx

# --- token minting: one refresh per account, shared by the whole app ---------
# The JWT dies every half hour, and every subsystem that talks to Dispatcharr
# (discover, the EPG refresh, darrvod, playback) used to stampede POST
# /accounts/token/ the moment it expired. Dispatcharr rate-limits that
# endpoint and answers 429 to the losers, and every build that lost walked
# away with zero channels (the nowon row went RTVE-only, seen live
# 2026-12-14). Every caller now funnels through get_token: one refresh is in
# flight per account at a time, and a freshly minted token is handed to the
# followers instead of a second POST.

_token_locks: dict[str, asyncio.Lock] = {}
_fresh: dict[str, tuple[float, str]] = {}     # "base|user" -> (minted, token)
_FRESH_WINDOW = 20.0    # s a fresh token is reused across callers
_RETRY_DELAY = 1.5      # s to wait before retrying a rate-limited mint


async def get_token(base: str, username: str, password: str) -> str:
    key = f"{base}|{username}"
    async with _token_locks.setdefault(key, asyncio.Lock()):
        hit = _fresh.get(key)
        if hit and time.monotonic() - hit[0] < _FRESH_WINDOW:
            return hit[1]         # a parallel caller just minted it
        async with httpx.AsyncClient(timeout=20) as c:
            r = None
            for attempt in (0, 1):
                r = await c.post(f"{base}/api/accounts/token/",
                                 json={"username": username,
                                       "password": password})
                if r.status_code != 429 or attempt:
                    break
                # rate limited: one quiet retry — the limiter is per minute,
                # and a second burst only digs the hole deeper
                await asyncio.sleep(_RETRY_DELAY)
            r.raise_for_status()
            tok = r.json()["access"]
            _fresh[key] = (time.monotonic(), tok)
            return tok


async def refresh_token(cfg: dict) -> tuple[str, dict]:
    """The JWT expires: ask for a new one with the credentials from the config.
    Returns (token, updated_cfg); persisting it is up to the caller."""
    tok = await get_token(cfg["url"], cfg["username"], cfg["password"])
    return tok, {**cfg, "token": tok}


async def _get(base: str, token: str, path: str, params: dict | None = None,
               timeout: float = 30):
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.get(f"{base}{path}", params=params,
                        headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        return r.json()


async def list_groups(base: str, token: str) -> dict[int, str]:
    data = await _get(base, token, "/api/channels/groups/")
    rows = data.get("results", data) if isinstance(data, dict) else data
    return {g["id"]: g.get("name", "?") for g in rows}


async def list_channels(base: str, token: str) -> list[dict]:
    """All channels (paging through), with group resolved.

    Dispatcharr allows overriding name/number/logo/group per channel: the
    `effective_*` fields are what the user sees, always prefer them.
    EPG doesn't come here (epg_data is always null in the listing): it comes
    via grid, see get_grid()."""
    groups = await list_groups(base, token)
    out: list[dict] = []
    page, seen = 1, 0
    while page <= 50:
        data = await _get(base, token, "/api/channels/channels/",
                          {"page": page, "page_size": 200})
        results = data.get("results", [])
        for ch in results:
            num = (ch.get("effective_channel_number")
                   or ch.get("channel_number"))
            if isinstance(num, float) and num.is_integer():
                num = int(num)   # 1.0 → 1: reads terribly on screen
            out.append({
                "id": ch["id"],
                "uuid": ch.get("uuid"),
                "name": (ch.get("effective_name") or ch.get("name")
                         or ch.get("tvg_name") or "?"),
                "number": num,
                "group": groups.get(ch.get("effective_channel_group_id")
                                    or ch.get("channel_group_id")),
                "logo_id": ch.get("effective_logo_id") or ch.get("logo_id"),
                # grid key for channels not matched by uuid
                "tvg": ch.get("effective_tvg_id") or ch.get("tvg_id"),
            })
        seen += len(results)
        if not data.get("next") or not results:
            break
        page += 1
    out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
    return out


async def get_grid(base: str, token: str, days: int = 1) -> list[dict]:
    """Guide from now up to +`days` days (one request: ~300 KB for a day,
    ~40 MB for the whole year).

    Each program comes with `tvg_id`, which is the **channel uuid** that
    Dispatcharr has it matched to (or the text tvg_id on old channels): match
    it against channel.uuid and, failing that, against channel.tvg."""
    data = await _get(base, token, "/api/epg/grid/", {"days": days},
                      timeout=120)
    return data.get("data", data) if isinstance(data, dict) else data


async def channel_streams(base: str, token: str, channel_id: int) -> list[dict]:
    data = await _get(base, token, f"{base}/api/channels/channels/{channel_id}/streams/")
    return data.get("results", data if isinstance(data, list) else [])


async def get_logo(base: str, token: str, logo_id: int) -> httpx.Response:
    """Logo image: the registry entry carries `cache_url` (Dispatcharr local
    cache) or `url` (remote, e.g. picons on GitHub). We proxy it so the
    browser doesn't depend on the external origin or its CORS.

    Dispatcharr's cache_url is filled on demand and answers 404
    («Remote image temporarily unavailable») when the origin fails or is
    saturated: if it fails, we try the direct remote URL before giving up.
    The token only travels to Dispatcharr, never to third parties (GitHub…)."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        meta = await _get(base, token, f"/api/channels/logos/{logo_id}/")
        last: Exception | None = None
        for src in (meta.get("cache_url"), meta.get("url")):
            if not src:
                continue
            try:
                hdrs = {"Authorization": f"Bearer {token}"} if src.startswith(base) else {}
                r = await c.get(src, headers=hdrs)
                r.raise_for_status()
                return r
            except httpx.HTTPError as e:
                last = e
        raise last or httpx.HTTPError(f"logo {logo_id} has no image")
