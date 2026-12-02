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
    """Todos los canales (paginando), con grupo resuelto.

    Dispatcharr permite sobrescribir nombre/número/logo/grupo por canal: los
    campos `effective_*` son los que ve el usuario, úsalos siempre primero.
    El EPG no viene aquí (epg_data siempre null en el listado): va por grid,
    ver get_grid()."""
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
                num = int(num)   # 1.0 → 1: en pantalla se lee fatal
            out.append({
                "id": ch["id"],
                "uuid": ch.get("uuid"),
                "name": (ch.get("effective_name") or ch.get("name")
                         or ch.get("tvg_name") or "?"),
                "number": num,
                "group": groups.get(ch.get("effective_channel_group_id")
                                    or ch.get("channel_group_id")),
                "logo_id": ch.get("effective_logo_id") or ch.get("logo_id"),
                # clave del grid para canales no emparejados por uuid
                "tvg": ch.get("effective_tvg_id") or ch.get("tvg_id"),
            })
        seen += len(results)
        if not data.get("next") or not results:
            break
        page += 1
    out.sort(key=lambda c: (c["number"] is None, c["number"] or 0, c["name"]))
    return out


async def get_grid(base: str, token: str, days: int = 1) -> list[dict]:
    """Guía desde ahora hasta +`days` días (una petición: ~300 KB a un día,
    ~40 MB al año entero).

    Cada programa viene con `tvg_id`, que es el **uuid del canal** al que
    Dispatcharr lo tiene emparejado (o el tvg_id de texto en canales
    antiguos): hay que casarlo con canal.uuid y, si no, con canal.tvg."""
    data = await _get(base, token, "/api/epg/grid/", {"days": days},
                      timeout=120)
    return data.get("data", data) if isinstance(data, dict) else data


async def channel_streams(base: str, token: str, channel_id: int) -> list[dict]:
    data = await _get(base, token, f"/api/channels/channels/{channel_id}/streams/")
    return data.get("results", data if isinstance(data, list) else [])


async def get_logo(base: str, token: str, logo_id: int) -> httpx.Response:
    """Imagen del logo: el registro trae `cache_url` (caché local de
    Dispatcharr) o `url` (remota, p. ej. picons en GitHub). Se hace de proxy
    para que el navegador no dependa del origen externo ni de su CORS.

    La cache_url de Dispatcharr se llena bajo demanda y responde 404
    («Remote image temporarily unavailable») cuando el origen falla o está
    saturado: si falla, se intenta la URL remota directa antes de rendirse.
    El token solo viaja a Dispatcharr, nunca a terceros (GitHub…)."""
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
        raise last or httpx.HTTPError(f"logo {logo_id} sin imagen")
