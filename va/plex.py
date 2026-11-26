"""Cliente Plex (F1): pin flow de MyPlex + servidores/librerías/metadatos.

Gotchas verificados en docs/plex-api.md:
- Accept: application/json obligatorio (si no, XML).
- includeDetails=1 para que las listas traigan Stream[].
- Las secciones frías tardan ~10-20 s: timeouts generosos.
"""
import secrets

import httpx

from . import __version__

MYPLEX = "https://plex.tv"


def push_watched(base: str, token: str, client: str, rating_key: str,
                 watched: bool) -> None:
    """Marca/desmarca visto en Plex con la cuenta dueña de la librería.

    El camino que usa PlexAPI: `/:/scrobble` (marca visto de golpe si no
    había sesión) y `/:/unscrobble` (lo limpia). Es bloqueante: llámalo
    desde un hilo, nunca desde el bucle de eventos."""
    verb = "scrobble" if watched else "unscrobble"
    url = f"{base}/:/{verb}"
    r = httpx.Client(timeout=10).get(url, headers=headers(client, token),
                                     params={"key": rating_key,
                                             "identifier": "com.plexapp.plugins.library"})
    if r.status_code >= 400:
        raise RuntimeError(f"Plex {r.status_code} en /:/{verb}")


def push_progress(base: str, token: str, client: str, rating_key: str,
                  position_s: int, duration_s: int) -> None:
    """Deja el punto de reanudación en Plex (`/:/progress`, state=paused), que
    es lo que alimenta su «seguir viendo». Lo visto del todo ya viaja con
    /:/scrobble; esto es el a-medias. Bloqueante: desde un hilo."""
    r = httpx.Client(timeout=10).put(
        f"{base}/:/progress", headers=headers(client, token),
        params={"key": rating_key, "identifier": "com.plexapp.plugins.library",
                "time": int(position_s) * 1000, "duration": int(duration_s) * 1000,
                "state": "paused"})
    if r.status_code >= 400:
        raise RuntimeError(f"Plex {r.status_code} en /:/progress")


def push_watchlist(base: str, token: str, client: str, rating_key: str,
                   add: bool) -> None:
    """Pon/quita el ítem del watchlist de la cuenta Plex. Ojo: el watchlist no
    vive en el PMS, vive en la nube de Plex (discover.provider.plex.tv) y
    identifica el ítem por su guid online (`plex://movie/…`), no por su
    ratingKey local: primero preguntamos el guid al servidor y luego vamos a
    la nube. Plex no tiene «favoritos»: el watchlist es lo más parecido.
    Bloqueante: desde un hilo."""
    with httpx.Client(timeout=15) as c:
        r = c.get(f"{base}/library/metadata/{rating_key}", headers=headers(client, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"]["Metadata"][0]
        guid = md.get("guid") or ""
        if not guid.startswith("plex://"):
            raise RuntimeError(f"ítem {rating_key} sin guid online ({guid!r})")
        action = "addToWatchlist" if add else "removeFromWatchlist"
        r = c.put(f"https://discover.provider.plex.tv/actions/{action}",
                  headers=headers(client, token),
                  params={"ratingKey": guid.rsplit("/", 1)[-1]})
        if r.status_code >= 400:
            raise RuntimeError(f"Plex {r.status_code} en {action}")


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


# --- pin flow (login por cuenta, no token pegado) ---

async def start_pin(client_id: str) -> dict:
    """Crea un pin en MyPlex; el usuario lo introduce en plex.tv/link.
    Ojo: /api/v2/pins responde JSON pelado (sin MediaContainer) y Plex
    genera él solo el código de 4 caracteres."""
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"{MYPLEX}/api/v2/pins",
                         params={"pin": secrets.token_hex(2).upper()},
                         headers=headers(client_id))
        r.raise_for_status()
        mc = r.json()
    return {"id": mc["id"], "code": mc["code"]}


async def poll_pin(client_id: str, pin_id: str | int) -> dict:
    """¿Lo ha reclamado ya el usuario? Si sí, devolvemos su token de cuenta."""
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


# --- servidores y librerías ---

async def get_servers(token: str, client_id: str) -> list[dict]:
    """Servidores PMS accesibles con ese token de cuenta (los propios primero)."""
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
        # preferimos la conexión local (más rápida y sin HTTPS de myplex)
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


# --- navegación ---

async def search_items(base: str, token: str, client_id: str, section_key: str,
                       kind: str, query: str, size: int = 25) -> list[dict]:
    """Búsqueda moderna de Plex (el `query=` de /all está muerto en 1.43)."""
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
        # los guías (tmdb://…) en la propia lista: los badges «en biblioteca»
        # de la rejilla se resuelven con ellos, sin una consulta por tarjeta
        "includeGuids": "1",
    }
    if item_type:
        params["type"] = item_type   # p.ej. "3" = todos los episodios sueltos
    if query:
        params["query"] = query
    if genre:
        # id(s) numéricos de /library/sections/{k}/genre. Si se repite el
        # parámetro Plex hace INTERSECCIÓN (AND) sobre su taxonomía de
        # géneros — que es justo la semántica multi-género de VA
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


async def inprogress_items(base: str, token: str, client_id: str,
                           section_key: str, size: int = 50) -> list[dict]:
    """Lo empezado y no terminado de una sección de PELIS (`filter=inprogress=1`):
    es lo que Plex guarda de ver FUERA de VA (la app de la tele, el móvil), que
    aquí no tiene fila en watch_states. Ojo: httpx con `params` reemplaza la
    query de la URL, no la fusiona — el filter viaja dentro de params
    (Plex decodifica el `inprogress%3D1` sin más). El viewOffset suele venir
    a nivel de Metadata, pero no siempre: si no, se rebusca en Media→Part."""
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/all",
                        params={"filter": "inprogress=1",
                                "includeDetails": "1"},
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
        out.append(it)
    return out


async def inprogress_shows(base: str, token: str, client_id: str,
                           section_key: str) -> list[dict]:
    """Series empezadas y no terminadas de una sección TV. Ojo: en secciones
    de series el `filter=inprogress=1` a pelo devuelve TEMPORADAS de todas
    las series en curso (incluidas las terminadas: hay que mirar la serie
    entera), y `sort=`/tamaño de contenedor se ignora — pedimos los shows
    (`type=2`) y ordenamos por lastViewedAt en casa."""
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/all",
                        params={"type": "2", "filter": "inprogress=1"},
                        headers=headers(client_id, token))
        r.raise_for_status()
        mc = r.json()["MediaContainer"]
    return [_item(m) for m in mc.get("Metadata", [])]


async def show_episodes(base: str, token: str, client_id: str,
                        show_key: str) -> list[dict]:
    """Todos los episodios de una serie (allLeaves) con viewOffset y duración
    rebuscados en Media→Part: es lo que necesita `watch` para elegir el
    siguiente por ver, sin otro viaje."""
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(f"{base}/library/metadata/{show_key}/allLeaves",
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
        raise ValueError("item no encontrado")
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
    """Todos los episodios de una serie de golpe (orden cronológico)."""
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.get(f"{base}/library/metadata/{rating_key}/allLeaves",
                        headers=headers(client_id, token))
        r.raise_for_status()
        md = r.json()["MediaContainer"]
    return [_item(m) for m in md.get("Metadata", [])]


async def get_genres(base: str, token: str, client_id: str,
                     section_key: str) -> list[dict]:
    """Etiquetas de género de una sección: [{key, title}]. El key es el id
    numérico que luego acepta /all?genre= — no el título."""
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
    """Pide a Plex que re-escanee la sección: es lo único que actualiza ficheros
    cambiados o metadatos corregidos a mano. Es asíncrono en Plex (responde al
    instante y escanea de fondo)."""
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{base}/library/sections/{section_key}/refresh",
                        headers=headers(client_id, token))
        r.raise_for_status()


# --- simplificación de metadatos para la SPA ---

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
        "viewOffset": m.get("viewOffset", 0),   # ms: punto de reanudación de Plex
        "index": m.get("index"),      # episodio
        "parentIndex": m.get("parentIndex"),  # temporada
        "grandparentRatingKey": m.get("grandparentRatingKey"),
        "grandparentTitle": m.get("grandparentTitle"),
        "parentTitle": m.get("parentTitle"),
        # contadores para las fichas estilo MA (series → temporadas/episodios)
        "childCount": m.get("childCount"),
        "leafCount": m.get("leafCount"),
        "viewedLeafCount": m.get("viewedLeafCount"),
        "lastViewedAt": m.get("lastViewedAt"),
        "originallyAvailableAt": m.get("originallyAvailableAt"),
        # tmdb://… etc.: la rejilla los usa para el badge «en biblioteca»
        "guids": [g.get("id") for g in (m.get("Guid") or []) if g.get("id")],
    }


def _detail(m: dict) -> dict:
    d = _item(m)
    d["studio"] = m.get("studio")
    d["tagline"] = m.get("tagline")
    d["rating"] = m.get("rating")
    # reparto (los primeros, con su miniatura para la ficha) y GUIDs externos
    # (imdb://, tmdb://…): la SPA los traduce a enlaces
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
    }
