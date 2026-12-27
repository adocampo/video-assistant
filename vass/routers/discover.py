"""GET /api/discover: the picker's home, pre-assembled.

One authenticated GET (same door as every picker endpoint: the device's
bearer token) answering the sections already mounted and in order. All the
assembly, the section clocks and the item contract live in vass/discover.py;
the picker paints what it receives, row by row.
"""
from fastapi import APIRouter, Depends
from sqlmodel import Session

from .. import discover as discover_mod
from ..auth import require_user
from ..db import User, get_session
from ..plugins import registry

router = APIRouter(prefix="/api", tags=["discover"])


@router.get("/discover")
async def discover(lang: str = "es",
                   fresh: str = "",
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    """The home's sections: cont / nowon / recent / trending, empties and
    failures absent. See vass/discover.py for the shape of every row.
    `fresh` (comma-separated section ids, or `all`) rebuilds those sections
    synchronously instead of answering from the cache: the web home asks for
    it on a hard load so the first paint is the truth; the minute poll and
    the picker ride the cached path."""
    return {"sections": await discover_mod.sections(
        db, user.id, lang, fresh=discover_mod.parse_fresh(fresh))}


@router.get("/discover/plugins/all")
async def discover_plugins_all(lang: str = "es",
                               user: User = Depends(require_user),
                               db: Session = Depends(get_session)):
    """The full grid behind the streaming row's «see all» (the owner, 27-dic):
    every lending provider at its deeper page, same item shape as the row so
    the web opens the very same fichas. Dead providers are filtered at answer
    time: the grid rides a cache, the switch is law."""
    items = await discover_mod.plugins_all(db, lang)
    live = registry.live_provider_ids()
    return {"items": [it for it in items
                      if not discover_mod._provider_dead(it, live)]}
