"""/api/plugins endpoints: plugin status, fan-out search, install/uninstall,
and marketplace (remote catalog + install/uninstall/update).

Everything touched here goes through the Registry's guardrails first: a dead
plugin shows up here, but it can't take any of these endpoints down.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session

from .. import marketplace, playback
from .. import discover as discover_mod
from .. import watch as watch_mod
from ..auth import require_admin, require_user
from ..db import User, get_session
from ..plugins import icon_problem, registry

api = APIRouter(prefix="/api/plugins", tags=["plugins"])


@api.get("")
def list_plugins(user: User = Depends(require_user)):
    out = registry.status()
    # each row says whether VA installed it (marketplace): the SPA only
    # offers «uninstall» where it can actually deliver it
    for p in out:
        p["marketplace"] = marketplace.installed_via_marketplace(p["id"])
    return out


@api.get("/search")
async def search(q: str, limit: int = 20, user: User = Depends(require_user)):
    if not q.strip():
        raise HTTPException(400, "query is missing")
    return await registry.search_all(q.strip(), max(1, min(limit, 50)))


@api.get("/browse/{provider}")
async def browse_provider(provider: str, q: str = "", limit: int = 60,
                          offset: int = 0, genre: str = "",
                          user: User = Depends(require_user)):
    """Grid of a navigable provider (those implementing `browse`): Browse
    treats them as one more source, with its optional filter. Offset paging
    (contract browse(query, limit, offset=0)): `more` says whether another
    page is worth waiting for — full page and paging provider; old plugins
    without offset always return their single page with more=false.
    A plugin that declared `capabilities.browse: false` isn't a navigable
    source: 404, whatever its providers implement underneath.
    `genre` is the optional genre filter (contract genre keyword): when the
    provider declares it the core passes it through and answers
    `genre_filtered: true` — the rows are the provider's own promise. When it
    doesn't, the rows come unfiltered and `genre_filtered: false` says the
    SPA must do the cutting itself (rows without genre data don't survive)."""
    lim, off = max(1, min(limit, 100)), max(0, offset)
    g = genre.strip()
    if registry.owner_of(provider) and not registry.navigable(provider):
        raise HTTPException(404, f"provider {provider} is not a navigable source")
    try:
        items = await registry.browse(provider, q.strip() or None, lim, off, g)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"items": items, "offset": off, "limit": lim,
            "more": len(items) == lim and registry.browse_pages(provider),
            "genre_filtered": bool(g) and registry.browse_honors_genre(provider)}


@api.post("/{plugin_id}/providers/{provider}/enable")
def enable_provider(plugin_id: str, provider: str,
                    user: User = Depends(require_admin)):
    """A plugin provider can be turned off by hand (it doesn't show in
    Browse/Search/TV, doesn't resolve): the rest of the plugin stays alive."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    out = registry.set_provider_enabled(provider, True)
    discover_mod.invalidate()    # the row may have been holding its shelves
    return out


@api.post("/{plugin_id}/providers/{provider}/disable")
def disable_provider(plugin_id: str, provider: str,
                     user: User = Depends(require_admin)):
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    out = registry.set_provider_enabled(provider, False)
    discover_mod.invalidate()    # no trace of an off provider to click
    return out


@api.get("/{plugin_id}/detail")
async def detail(plugin_id: str, provider: str, ref: str, page: int = 0,
                 user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    """Card of a plugin item (metadata + audio/subtitle tracks).
    `ref` is opaque: the plugin produces it in search/browse and opens it
    itself. A provider without detail() still gets a card: what its resolve
    announces (description, duration, tracks) — real metadata either way.
    `page` asks for the second, third… page of a card that paginates its
    episode list (the provider must take the argument; see docs/plugins.md)."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    if registry.has_detail(provider):
        try:
            card = await registry.detail(provider, ref, max(0, page))
        except LookupError as e:
            raise HTTPException(404, str(e))
        # the resolution ladder, the channel and the file facts live in the
        # resolve's announcement (the contract): a provider that paints its
        # own card gets them grafted — cached per ref, so the card never pays
        # an extraction per visit, and silent when the resolve doesn't offer.
        # A card that already announces everything pays no extraction at all.
        if isinstance(card, dict) and (not card.get("qualities")
                                       or not card.get("channel_ref")
                                       or not card.get("file")
                                       or not card.get("drm")):
            extra = await playback.announced_extra(provider, ref)
            if not card.get("qualities") and extra.get("qualities"):
                card["qualities"] = extra["qualities"]
            if extra.get("channel_ref") and not card.get("channel_ref"):
                card["channel_ref"] = extra["channel_ref"]
                if extra.get("channel_name") and not card.get("channel_name"):
                    card["channel_name"] = extra["channel_name"]
            if extra.get("file") and not card.get("file"):
                card["file"] = extra["file"]
            if extra.get("drm") and not card.get("drm"):
                card["drm"] = extra["drm"]
        # the resume point of this very video rides too: VA's ledger merged
        # over whatever the card announced — the ficha resumes from there
        # (the same dual source the section grid wears)
        if isinstance(card, dict):
            watch_mod.graft_item_progress(db, getattr(user, "id", None),
                                          watch_mod.plugin_key(provider, ref),
                                          card)
        return card
    try:
        card = await playback.announced_card(provider, ref)
        watch_mod.graft_item_progress(db, getattr(user, "id", None),
                                      watch_mod.plugin_key(provider, ref), card)
        return card
    except LookupError as e:
        raise HTTPException(404, str(e))


@api.get("/{plugin_id}/sections")
async def hub_sections(plugin_id: str, provider: str,
                       user: User = Depends(require_user)):
    """The subsections a provider offers in the Plugins hub (contract:
    `sections()`). A provider that doesn't declare them answers 404: the SPA
    degrades with a message, it never paints a half-section."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    try:
        return {"provider": provider, "sections": await registry.sections(provider)}
    except LookupError as e:
        raise HTTPException(404, str(e))


@api.get("/{plugin_id}/section")
async def hub_section(plugin_id: str, provider: str, id: str,
                      limit: int = 60, offset: int = 0,
                      user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Items of one hub subsection (contract: `section(id, limit, offset=0)`).
    Same paging answer as browse: `more` only when the page came back full and
    the provider accepts the offset."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    lim, off = max(1, min(limit, 100)), max(0, offset)
    try:
        items = await registry.section(provider, id, lim, off)
    except LookupError as e:
        raise HTTPException(404, str(e))
    # the dual source rides with the items: whatever the plugin announced
    # (progress_pct/resume_seconds — its own resume marks) merges with VA's
    # ledger for the same ref, the larger wins (the «visto también aquí»
    # contract — docs/plugins.md)
    watch_mod.graft_progress(db, getattr(user, "id", None), provider, items)
    return {"items": items, "offset": off, "limit": lim,
            "more": len(items) == lim and registry.section_pages(provider)}


@api.get("/{plugin_id}/resolve")
async def resolve(plugin_id: str, provider: str, ref: str,
                  user: User = Depends(require_user)):
    """`ref` is opaque: the plugin produces it in search and resolves it itself."""
    if registry.owner_of(provider) != plugin_id:
        raise HTTPException(404, f"provider {provider} doesn't belong to {plugin_id}")
    try:
        return await registry.resolve(provider, ref)
    except LookupError as e:
        raise HTTPException(404, str(e))


@api.get("/{plugin_id}/icon")
def plugin_icon(plugin_id: str, user: User = Depends(require_user)):
    """The plugin's own square icon: the manifest's `icon` names a file
    shipped inside the package (the owner wants real brand art on the
    plugin cards, not the generic puzzle on everything). 404 when the
    plugin ships none — the card falls back to the puzzle. The icon policy
    (square PNG at an allowed size) is re-checked here so a manifest can
    never serve art the installer would have rejected."""
    info = registry.plugins.get(plugin_id)
    name = ((info.manifest.get("icon") if info else "") or "").strip()
    if not info or not name:
        raise HTTPException(404, "plugin has no icon")
    problem = icon_problem(info.dir, name)
    if problem:
        raise HTTPException(404, problem)
    f = (Path(info.dir) / name).resolve()
    return FileResponse(f, headers={"Cache-Control": "public, max-age=86400"})


@api.post("/{plugin_id}/enable")
def enable(plugin_id: str, user: User = Depends(require_admin)):
    try:
        out = registry.set_enabled(plugin_id, True)
    except KeyError:
        raise HTTPException(404, f"unknown plugin: {plugin_id}")
    discover_mod.invalidate()
    return out


@api.post("/{plugin_id}/disable")
def disable(plugin_id: str, user: User = Depends(require_admin)):
    try:
        out = registry.set_enabled(plugin_id, False)
    except KeyError:
        raise HTTPException(404, f"unknown plugin: {plugin_id}")
    discover_mod.invalidate()    # the owner's rule: off means gone, no refresh
    return out


class ConfigIn(BaseModel):
    patch: dict


@api.get("/{plugin_id}/config")
def get_config(plugin_id: str, user: User = Depends(require_admin)):
    if plugin_id not in registry.plugins:
        raise HTTPException(404, f"unknown plugin: {plugin_id}")
    return registry.get_config(plugin_id)


@api.put("/{plugin_id}/config")
def put_config(plugin_id: str, payload: ConfigIn,
               user: User = Depends(require_admin)):
    if plugin_id not in registry.plugins:
        raise HTTPException(404, f"unknown plugin: {plugin_id}")
    return registry.set_config(plugin_id, payload.patch)


# ---- marketplace (remote catalog in the MA style) ----------------------------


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


class UninstallIn(DomainIn):
    purge: bool = False   # also delete the plugin's stored data (settings,
                          # sealed credentials): the UI must ask first


@api.post("/marketplace/install")
async def marketplace_install(payload: DomainIn,
                              user: User = Depends(require_admin)):
    try:
        return await marketplace.install(payload.domain)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:  # pip's log verbatim: it's the useful answer
        raise HTTPException(500, str(e))


@api.post("/marketplace/uninstall")
async def marketplace_uninstall(payload: UninstallIn,
                                user: User = Depends(require_admin)):
    try:
        return await marketplace.uninstall(payload.domain, purge=payload.purge)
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
