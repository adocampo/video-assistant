"""Plex client (F1): MyPlex pin flow + servers/libraries/metadata.

Gotchas verified in docs/plex-api.md:
- Accept: application/json is mandatory (otherwise XML).
- includeDetails=1 so lists bring Stream[].
- Cold sections take ~10-20 s: generous timeouts.
"""
import secrets

import httpx

from . import __version__

MYPLEX = "https://plex.tv"


def push_watched(base: str, token: str, client: str, rating_key: str,
                 watched: bool) -> None:
    """Marks/unmarks watched in Plex with the library owner's account.

    The path PlexAPI uses: `/:/scrobble` (marks watched outright if there
    was no session) and `/:/unscrobble` (clears it). It blocks: call it
    from a thread, never from the event loop."""
    verb = "scrobble" if watched else "unscrobble"
    url = f"{base}/:/{verb}"
    r = httpx.Client(timeout=10).get(url, headers=headers(client, token),
                                     params={"key": rating_key,
                                             "identifier": "com.plexapp.plugins.library"})
    if r.status_code >= 400:
        raise RuntimeError(f"Plex {r.status_code} on /:/{verb}")


def push_progress(base: str, token: str, client: str, rating_key: str,
                  position_s: int, duration_s: int) -> None:
    """Leaves the resume point in Plex (`/:/progress`, state=paused), which
    is what feeds its «continue watching». Fully-watched already travels with
    /:/scrobble; this is the in-progress part. Blocks: from a thread."""
    r = httpx.Client(timeout=10).put(
        f"{base}/:/progress", headers=headers(client, token),
        params={"key": rating_key, "identifier": "com.plexapp.plugins.library",
                "time": int(position_s) * 1000, "duration": int(duration_s) * 1000,
                "state": "paused"})
    if r.status_code >= 400:
        raise RuntimeError(f"Plex {r.status_code} on /:/progress")


def push_watchlist(base: str, token: str, client: str, rating_key: str,
                   add: bool) -> None:
    """Adds/removes the item from the Plex account's watchlist. Careful: the
    watchlist doesn't live in the PMS, it lives in Plex's cloud
    (discover.provider.plex.tv) and identifies the item by its online guid
    (`plex://movie/…`), not by its local ratingKey: first we ask the guid
    from the server and then we go to the cloud. Plex has no «favorites»:
    the watchlist is the closest thing. Blocks: from a thread."""
    with httpx.Client(timeout=15) as c:
        r = c.get(f"{base}/library/metadata/{rating_key}", headers=headers(client, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"]["Metadata"][0]
        guid = md.get("guid") or ""
        if not guid.startswith("plex://"):
            raise RuntimeError(f"item {rating_key} has no online guid ({guid!r})")
        action = "addToWatchlist" if add else "removeFromWatchlist"
        r = c.put(f"https://discover.provider.plex.tv/actions/{action}",
                  headers=headers(client, token),
                  params={"ratingKey": guid.rsplit("/", 1)[-1]})
        if r.status_code >= 400:
            raise RuntimeError(f"Plex {r.status_code} on {action}")


def headers(client_id: str, token: str | None = None) -> dict:
    h = {
        "X-Plex-Product": "Video Assistant",
        "X-Plex-Product-Version": __version__,
        "X-Plex-Client-Identifier": client_id,
        "X-Plex-Device": "server",
        "X-Plex-Device-Name": "Video Assistant",
        "X-Plex-Platform": "Linux",
        "Accept": "application/json",
    }
    if token:
        h["X-Plex-Token"] = token
    return h


# --- pin flow (account login, not a pasted token) ---

async def start_pin(client_id: str) -> dict:
    """Creates a pin at MyPlex; the user enters it at plex.tv/link.
    Careful: /api/v2/pins answers bare JSON (no MediaContainer) and Plex
    generates the 4-character code by itself."""
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"{MYPLEX}/api/v2/pins",
                         params={"pin": secrets.token_hex(2).upper()},
                         headers=headers(client_id))
        r.raise_for_status()
        mc = r.json()
    return {"id": mc["id"], "code": mc["code"]}


async def poll_pin(client_id: str, pin_id: str | int) -> dict:
    """Has the user claimed it yet? If so, we return their account token."""
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(f"{MYPLEX}/api/v2/pins/{pin_id}",
                        headers=headers(client_id))
        if r.status_code == 404:
            return {"status": "expired"}
        r.raise_for_status()
        mc = r.json()
        tok = mc.get("authToken") or mc.get("auth_token")
        if not tok:
            return {"status": "pending"}
        me = await c.get(f"{MYPLEX}/api/v2/user", headers=headers(client_id, tok))
        u = me.json() if me.is_success else {}
    return {
        "status": "claimed",
        "token": tok,
        "email": u.get("email"),
        "username": u.get("username"),
    }


# --- servers and libraries ---

async def get_servers(token: str, client_id: str) -> list[dict]:
    """PMS servers accessible with that account token (owned ones first)."""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{MYPLEX}/api/v2/resources",
                        params={"includeHttps": "1"},
                        headers=headers(client_id, token))
        r.raise_for_status()
        data = r.json()
    servers = data if isinstance(data, list) else data.get("servers", [])
    out = []
    for s in servers:
        if s.get("product") != "Plex Media Server":
            continue
        conns = s.get("connections") or []
        # we prefer the local connection (faster and without myplex HTTPS)
        conn = next((x for x in conns if x.get("local")), conns[0] if conns else None)
        if not conn:
            continue
        out.append({
            "machine_id": s.get("clientIdentifier"),
            "name": s.get("name") or "Plex",
            "base": conn["uri"].rstrip("/"),
            "access_token": s.get("accessToken") or token,
            "owned": bool(s.get("owned")),
        })
    return out


async def get_sections(base: str, token: str, client_id: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{base}/library/sections", headers=headers(client_id, token))
        r.raise_for_status()
        dirs = r.json()["MediaContainer"].get("Directory", [])
    return [
        {"key": d["key"], "title": d.get("title"), "kind": d.get("type"),
         "agent": d.get("agent")}
        for d in dirs if d.get("type") in ("movie", "show")
    ]


# --- navigation ---

async def search_items(base: str, token: str, client_id: str, section_key: str,
                       kind: str, query: str, size: int = 25) -> list[dict]:
    """Plex's modern search (the `query=` of /all is dead in 1.43)."""
    params = {
        "query": query,
        "sectionID": section_key,
        "types": "1" if kind == "movie" else "2",
        "limit": size,
    }
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}/library/search", params=params,
                        headers=headers(client_id, token))
        r.raise_for_status()
        mc = r.json()["MediaContainer"]
    out = []
    for sr in mc.get("SearchResult", []):
        md = sr.get("Metadata")
        for m in (md if isinstance(md, list) else [md]):
            if m:
                out.append(_item(m))
    return out


async def list_items(base: str, token: str, client_id: str, section_key: str,
                     start: int = 0, size: int = 60,
                     sort: str = "addedAt:desc", query: str | None = None,
                     item_type: str | None = None,
                     genre: str | None = None) -> dict:
    params = {
        "X-Plex-Container-Start": start,
        "X-Plex-Container-Size": size,
        "sort": sort,
        "includeDetails": "1",
        # the guids (tmdb://…) in the list itself: the grid's «in library»
        # badges resolve with them, without a query per card
        "includeGuids": "1",
    }
    if item_type:
        params["type"] = item_type   # e.g. "3" = all loose episodes
    if query:
        params["query"] = query
    if genre:
        # numeric id(s) from /library/sections/{k}/genre. If the parameter
        # repeats, Plex does INTERSECTION (AND) over its genre taxonomy —
        # which is exactly VASS's multi-genre semantics
        params["genre"] = genre.split(",")
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/all",
                        params=params, headers=headers(client_id, token))
        r.raise_for_status()
        mc = r.json()["MediaContainer"]
    return {
        "total": mc.get("totalSize") or mc.get("size") or 0,
        "start": start,
        "items": [_item(m) for m in mc.get("Metadata", [])],
    }


async def on_deck(base: str, token: str, client_id: str) -> list[dict]:
    """The list Plex's own app shows in its «Continue watching»
    (`/library/onDeck`): Plex's own cure for all sections at once
    — half-watched movies and, for each ongoing series, the episode to
    resume or the next unwatched one if none is started—. Don't confuse
    with `filter=inprogress=1`, which on TV sections returns almost the
    whole library (any series with unwatched episodes counts as «in
    progress») and would fill the row with documentaries and anime nobody
    has touched. viewOffset usually comes at Metadata level, but not always:
    if not, we dig in Media→Part. We add `librarySectionID` (the section
    each item belongs to) and `grandparentThumb` (the show's poster on
    episodes: the episode's thumb is a frame)."""
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}/library/onDeck",
                        params={"includeDetails": "1"},
                        headers=headers(client_id, token))
        r.raise_for_status()
        mc = r.json()["MediaContainer"]
    out = []
    for m in mc.get("Metadata", []):
        it = _item(m)
        if not it["viewOffset"] or not it["duration"]:
            for md in m.get("Media", []):
                it["duration"] = it["duration"] or md.get("duration")
                for pt in md.get("Part", []):
                    it["viewOffset"] = it["viewOffset"] or pt.get("viewOffset")
        it["librarySectionID"] = m.get("librarySectionID")
        it["grandparentThumb"] = m.get("grandparentThumb")
        out.append(it)
    return out


async def get_item(base: str, token: str, client_id: str, rating_key: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}/library/metadata/{rating_key}",
                        params={"includeDetails": "1"},
                        headers=headers(client_id, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"].get("Metadata", [])
    if not md:
        raise ValueError("item not found")
    return _detail(md[0])


async def get_children(base: str, token: str, client_id: str,
                       rating_key: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}/library/metadata/{rating_key}/children",
                        headers=headers(client_id, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"]
    return [_item(m) for m in md.get("Metadata", [])]


async def get_all_leaves(base: str, token: str, client_id: str,
                         rating_key: str) -> list[dict]:
    """All of a series' episodes at once (chronological order)."""
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.get(f"{base}/library/metadata/{rating_key}/allLeaves",
                        headers=headers(client_id, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"]
    return [_item(m) for m in md.get("Metadata", [])]


async def get_genres(base: str, token: str, client_id: str,
                     section_key: str) -> list[dict]:
    """Genre tags of a section: [{key, title}]. The key is the numeric id
    that /all?genre= later accepts — not the title."""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/genre",
                        headers=headers(client_id, token))
        r.raise_for_status()
        dirs = r.json()["MediaContainer"].get("Directory", [])
    return [{"key": d["key"], "title": d.get("title")} for d in dirs
            if d.get("title")]


async def fetch_image(base: str, token: str, client_id: str, path: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        return await c.get(f"{base}{path}", headers=headers(client_id, token))


async def refresh_section(base: str, token: str, client_id: str,
                          section_key: str) -> None:
    """Asks Plex to re-scan the section: it's the only thing that updates
    changed files or hand-corrected metadata. It's asynchronous on Plex's
    side (it answers instantly and scans in the background)."""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/refresh",
                        headers=headers(client_id, token))
        r.raise_for_status()


# --- metadata simplification for the SPA ---

def _item(m: dict) -> dict:
    return {
        "ratingKey": m.get("ratingKey"),
        "parentRatingKey": m.get("parentRatingKey"),
        "addedAt": m.get("addedAt"),
        "title": m.get("title"),
        "originalTitle": m.get("originalTitle"),
        "year": m.get("year"),
        "kind": m.get("type"),
        "leaf": m.get("leaf", 1),
        "summary": m.get("summary"),
        "thumb": m.get("thumb"),
        "art": m.get("art"),
        "duration": m.get("duration"),
        "contentRating": m.get("contentRating"),
        "genre": [g.get("tag") for g in m.get("Genre", []) if g.get("tag")],
        "viewCount": m.get("viewCount", 0),
        "viewOffset": m.get("viewOffset", 0),   # ms: Plex's resume point
        "index": m.get("index"),      # episode
        "parentIndex": m.get("parentIndex"),  # season
        "grandparentRatingKey": m.get("grandparentRatingKey"),
        "grandparentTitle": m.get("grandparentTitle"),
        "parentTitle": m.get("parentTitle"),
        # counters for MA-style cards (series → seasons/episodes)
        "childCount": m.get("childCount"),
        "leafCount": m.get("leafCount"),
        "viewedLeafCount": m.get("viewedLeafCount"),
        "lastViewedAt": m.get("lastViewedAt"),
        "originallyAvailableAt": m.get("originallyAvailableAt"),
        # tmdb://… etc.: the grid uses them for the «in library» badge
        "guids": [g.get("id") for g in (m.get("Guid") or []) if g.get("id")],
    }


def _detail(m: dict) -> dict:
    d = _item(m)
    d["studio"] = m.get("studio")
    d["tagline"] = m.get("tagline")
    d["rating"] = m.get("rating")
    # cast (the first ones, with their thumbnail for the card) and external
    # GUIDs (imdb://, tmdb://…): the SPA translates them into links
    d["cast"] = [{"name": r.get("tag"), "role": r.get("role"),
                  "thumb": r.get("thumb") or r.get("thumbnail")}
                 for r in (m.get("Role") or []) if r.get("tag")][:12]
    d["guids"] = [g.get("id") for g in (m.get("Guid") or []) if g.get("id")]
    medias = []
    for media in m.get("Media", []):
        parts = []
        for p in media.get("Part", []):
            parts.append({
                "id": p.get("id"),
                "key": p.get("key"),
                "file": p.get("file"),
                "size": p.get("size"),
                "container": p.get("container"),
                "video_streams": [_stream(s) for s in p.get("Stream", [])
                                  if s.get("streamType") == 1],
                "audio_streams": [_stream(s) for s in p.get("Stream", [])
                                  if s.get("streamType") == 2],
                "subtitle_streams": [_stream(s) for s in p.get("Stream", [])
                                     if s.get("streamType") == 3],
            })
        medias.append({
            "videoCodec": media.get("videoCodec"),
            "audioCodec": media.get("audioCodec"),
            "width": media.get("width"),
            "height": media.get("height"),
            "bitrate": media.get("bitrate"),
            # for the card's «media details» section: screen aspect ratio
            # and channel count of the default audio
            "aspectRatio": media.get("aspectRatio"),
            "audioChannels": media.get("audioChannels"),
            "parts": parts,
        })
    d["media"] = medias
    return d


def _stream(s: dict) -> dict:
    return {
        "id": s.get("id"),
        "index": s.get("index"),
        "codec": s.get("codec"),
        "language": s.get("language"),
        "languageTag": s.get("languageTag"),
        "title": s.get("displayTitle") or s.get("title"),
        "selected": bool(s.get("selected")),
        "default": bool(s.get("default")),
        "forced": bool(s.get("forced")),
        "bitDepth": s.get("bitDepth"),
        "channels": s.get("channels"),
        # for «media details»: aspect ratio and fps on video tracks, HDR
        "displayAspectRatio": s.get("displayAspectRatio"),
        "frameRate": s.get("frameRate"),
        "hdr": s.get("hdr"),
    }
