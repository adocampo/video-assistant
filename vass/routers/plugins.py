"""Endpoints /api/plugins: estado de plugins, búsqueda fan-out, alta/baja,
y marketplace (catálogo remoto + instalar/desinstalar/actualizar).

Todo lo que aquí se toca pasa antes por las guardas del Registry: un plugin
muerto se ve aquí, pero no puede tumbar ninguno de estos endpoints.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import marketplace
from ..auth import require_admin, require_user
from ..db import User
from ..plugins import registry

api = APIRouter(prefix="/api/plugins", tags=["plugins"])


@api.get("")
def list_plugins(user: User = Depends(require_user)):
    return registry.status()


@api.get("/search")
async def search(q: str, limit: int = 20, user: User = Depends(require_user)):
    if not q.strip():
        raise HTTPException(400, "falta la consulta")
    return await registry.search_all(q.strip(), max(1, min(limit, 50)))


@api.get("/browse/{provider}")
async def browse_provider(provider: str, q: str = "", limit: int = 60,
                          offset: int = 0, user: User = Depends(require_user)):
    """Rejilla de un proveedor navegable (los que implementan `browse`):
    Browse los trata como una fuente más, con su filtro opcional. Paginación
    por offset (contrato browse(query, limit, offset=0)): `more` dice si cabe
    esperar otra página — página llena y proveedor que pagina; los plugins
    viejos sin offset devuelven siempre su única página con more=false."""
    lim, off = max(1, min(limit, 100)), max(0, offset)
    try:
        items = await registry.browse(provider, q.strip() or None, lim, off)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"items": items, "offset": off, "limit": lim,
            "more": len(items) == lim and registry.browse_pages(provider)}


@api.post("/{plugin_id}/providers/{provider}/enable")
def enable_provider(plugin_id: str, provider: str,
                    user: User = Depends(require_admin)):
    """Un proveedor de plugin puede quedarse apagado a mano (no sale en
    Browse/Búsqueda/TV, no resuelve): el plugin sigue vivo lo demás."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"el proveedor {provider} no pertenece a {plugin_id}")
    return registry.set_provider_enabled(provider, True)


@api.post("/{plugin_id}/providers/{provider}/disable")
def disable_provider(plugin_id: str, provider: str,
                     user: User = Depends(require_admin)):
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"el proveedor {provider} no pertenece a {plugin_id}")
    return registry.set_provider_enabled(provider, False)


@api.get("/{plugin_id}/detail")
async def detail(plugin_id: str, provider: str, ref: str,
                 user: User = Depends(require_user)):
    """Ficha de un item de plugin (metadatos + pistas de audio/subtítulos).
    `ref` es opaco: lo produce el plugin en search/browse y él mismo lo abre."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"el proveedor {provider} no pertenece a {plugin_id}")
    try:
        return await registry.detail(provider, ref)
    except LookupError as e:
        raise HTTPException(404, str(e))


@api.get("/{plugin_id}/resolve")
async def resolve(plugin_id: str, provider: str, ref: str,
                  user: User = Depends(require_user)):
    """`ref` es opaco: lo produce el plugin en search y él mismo lo resuelve."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"el proveedor {provider} no pertenece a {plugin_id}")
    try:
        return await registry.resolve(provider, ref)
    except LookupError as e:
        raise HTTPException(404, str(e))


@api.post("/{plugin_id}/enable")
def enable(plugin_id: str, user: User = Depends(require_admin)):
    try:
        return registry.set_enabled(plugin_id, True)
    except KeyError:
        raise HTTPException(404, f"plugin desconocido: {plugin_id}")


@api.post("/{plugin_id}/disable")
def disable(plugin_id: str, user: User = Depends(require_admin)):
    try:
        return registry.set_enabled(plugin_id, False)
    except KeyError:
        raise HTTPException(404, f"plugin desconocido: {plugin_id}")


class ConfigIn(BaseModel):
    patch: dict


@api.get("/{plugin_id}/config")
def get_config(plugin_id: str, user: User = Depends(require_admin)):
    if plugin_id not in registry.plugins:
        raise HTTPException(404, f"plugin desconocido: {plugin_id}")
    return registry.get_config(plugin_id)


@api.put("/{plugin_id}/config")
def put_config(plugin_id: str, payload: ConfigIn,
               user: User = Depends(require_admin)):
    if plugin_id not in registry.plugins:
        raise HTTPException(404, f"plugin desconocido: {plugin_id}")
    return registry.set_config(plugin_id, payload.patch)


# ---- marketplace (catálogo remoto al estilo MA) ----------------------------


@api.get("/marketplace")
async def marketplace_get(refresh: bool = False,
                          user: User = Depends(require_user)):
    cat = await marketplace.catalog(force=refresh)
    return {**cat, "config": marketplace.config()}


class MarketplaceConfigIn(BaseModel):
    enabled: bool | None = None
    url: str | None = None


@api.put("/marketplace")
def marketplace_put(payload: MarketplaceConfigIn,
                    user: User = Depends(require_admin)):
    return marketplace.set_config(payload.model_dump(exclude_none=True))


class DomainIn(BaseModel):
    domain: str


@api.post("/marketplace/install")
async def marketplace_install(payload: DomainIn,
                              user: User = Depends(require_admin)):
    try:
        return await marketplace.install(payload.domain)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:  # el log de pip tal cual: es la respuesta útil
        raise HTTPException(500, str(e))


@api.post("/marketplace/uninstall")
async def marketplace_uninstall(payload: DomainIn,
                                user: User = Depends(require_admin)):
    try:
        return await marketplace.uninstall(payload.domain)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))


@api.post("/marketplace/update")
async def marketplace_update(payload: DomainIn,
                             user: User = Depends(require_admin)):
    try:
        return await marketplace.update(payload.domain)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))
