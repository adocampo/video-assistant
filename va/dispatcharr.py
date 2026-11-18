"""Cliente Dispatcharr (IPTV): JWT + canales + grupos + logos + streams.

API verificada en la doc oficial (_autodocs): auth POST /api/accounts/token/
{username,password} → {access}; canales GET /api/channels/channels/ paginado;
logos GET /api/channels/logos/{id}/image/; streams del canal
GET /api/channels/channels/{id}/streams/; proxy propio
GET /stream/channel/{id}/master.m3u8.
"""
import httpx


async def get_token(base: str, username: str, password: str) -> str:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"{base}/api/accounts/token/",
                         json={"username": username, "password": password})
        r.raise_for_status()
        return r.json()["access"]


async def refresh_token(cfg: dict) -> tuple[str, dict]:
    """El JWT caduca: pedir uno nuevo con las credenciales del config.
    Devuelve (token, cfg_actualizado); persistirlo corre a cargo del llamante."""
    tok = await get_token(cfg["url"], cfg["username"], cfg["password"])
    return tok, {**cfg, "token": tok}


async def _get(base: str, token: str, path: str, params: dict | None = None):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{base}{path}", params=params,
                        headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        return r.json()


async def list_groups(base: str, token: str) -> dict[int, str]:
    data = await _get(base, token, "/api/channels/groups/")
    rows = data.get("results", data) if isinstance(data, dict) else data
    return {g["id"]: g.get("name", "?") for g in rows}


async def list_channels(base: str, token: str) -> list[dict]:
    """Todos los canales (paginando), con grupo resuelto y EPG actual."""
    groups = await list_groups(base, token)
    out: list[dict] = []
    page, seen = 1, 0
    while page <= 50:
        data = await _get(base, token, "/api/channels/channels/",
                          {"page": page, "page_size": 200})
        results = data.get("results", [])
        for ch in results:
            epg = ch.get("epg_data") or {}
            out.append({
                "id": ch["id"],
                "uuid": ch.get("uuid"),
                "name": ch.get("name") or ch.get("tvg_name") or "?",
                "number": ch.get("number") or ch.get("channel_number"),
                "group": groups.get(ch.get("group") or ch.get("channel_group_id")),
                "logo_id": ch.get("logo") or ch.get("logo_id"),
                "epg_now": epg.get("title"),
            })
        seen += len(results)
        if not data.get("next") or not results:
            break
        page += 1
    out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
    return out


async def channel_streams(base: str, token: str, channel_id: int) -> list[dict]:
    data = await _get(base, token, f"/api/channels/channels/{channel_id}/streams/")
    return data.get("results", data if isinstance(data, list) else [])


async def get_logo(base: str, token: str, logo_id: int) -> httpx.Response:
    """Imagen del logo: el registro trae `cache_url` (caché local de
    Dispatcharr) o `url` (remota, p. ej. picons en GitHub). Se hace de proxy
    para que el navegador no dependa del origen externo ni de su CORS."""
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        meta = await _get(base, token, f"/api/channels/logos/{logo_id}/")
        src = meta.get("cache_url") or meta.get("url")
        if not src:
            raise httpx.HTTPError(f"logo {logo_id} sin imagen")
        # el token solo viaja a Dispatcharr, nunca a terceros (GitHub…)
        hdrs = {"Authorization": f"Bearer {token}"} if src.startswith(base) else {}
        r = await c.get(src, headers=hdrs)
        r.raise_for_status()
        return r
