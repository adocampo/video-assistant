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

router = APIRouter(prefix="/api", tags=["discover"])


@router.get("/discover")
async def discover(lang: str = "es",
                   user: User = Depends(require_user),
                   db: Session = Depends(get_session)):
    """The home's sections: cont / nowon / recent / trending, empties and
    failures absent. See vass/discover.py for the shape of every row."""
    return {"sections": await discover_mod.sections(db, user.id, lang)}
