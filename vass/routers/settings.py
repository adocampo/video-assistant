"""Global settings: today only PGS subtitle burning (hidden in
Settings → System). Applied hot: transcode and preheat read the in-memory
flag that vass/settings.py synchronizes.

Also here: per-user preferences (GET/PUT /api/prefs). They live in KV under
prefs:{user.id} so they follow the user across browsers — today the subtitle
style of the integrated web player."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, delete

from .. import settings as settings_mod
from ..auth import require_user
from ..db import KV, User, get_session, kv_put

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
def get_settings(user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    d = settings_mod.load(db)
    # the internal reference patterns so the UI can show them as
    # placeholders when the user leaves the field empty
    d["partRegexDefault"] = settings_mod.PART_RX_DEFAULT
    d["cutRegexDefault"] = settings_mod.CUT_RX_DEFAULT
    return d


class SettingsIn(BaseModel):
    pgsSubs: bool | None = None
    groupSync: bool | None = None
    tmdbApiKey: str | None = None
    epgDays: int | None = None
    epgRefreshMins: int | None = None
    movieDetail: str | None = None
    # the hero switches (owner, 21-dic): what autoplays + per-source sound +
    # fallback. The old trailerAutoplay (four modes, or the boolean before
    # them) still rides for old clients: the server migrates it to the switches
    heroAuto: str | None = None
    heroTrailerSound: bool | None = None
    heroThemeSound: bool | None = None
    heroFallback: bool | None = None
    trailerAutoplay: str | bool | None = None
    seerrUrl: str | None = None
    seerrApiKey: str | None = None
    omdbApiKey: str | None = None
    haUrl: str | None = None
    haToken: str | None = None
    partRegex: str | None = None
    cutRegex: str | None = None
    junkRegex: str | None = None


@router.put("/settings")
def put_settings(payload: SettingsIn, user: User = Depends(require_user),
                 db: Session = Depends(get_session)):
    try:
        return settings_mod.save(db, payload.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(400, str(e))


# --- per-user preferences -------------------------------------------------------
#
# The web player's subtitle style: RTVE's VTT carries no STYLE block, so the
# opaque box the owner saw is the browser's own cue rendering — restyleable
# from our side with ::cue. The style is per user (KV prefs:{user.id}), not a
# global setting: whoever shares the server paints their own subtitles.

PREF_DEFAULTS = {"subStyle": "default", "subColor": "white",
                 "searchHistory": []}


class PrefsIn(BaseModel):
    subStyle: Literal["default", "box", "outline"] | None = None
    subColor: Literal["white", "yellow"] | None = None
    # the palette's «recent searches»: plain strings, newest first; the
    # server trims blanks and caps the list so a browser can't grow it forever
    searchHistory: list[str] | None = None


def _prefs_of(db: Session, user: User) -> dict:
    d = dict(PREF_DEFAULTS)
    r = db.get(KV, f"prefs:{user.id}")
    if r:
        try:
            d.update(json.loads(r.value))
        except ValueError:
            pass          # a broken blob is no reason to lose the defaults
    return d


@router.get("/prefs")
def get_prefs(user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    return _prefs_of(db, user)


@router.put("/prefs")
def put_prefs(payload: PrefsIn, user: User = Depends(require_user),
              db: Session = Depends(get_session)):
    d = _prefs_of(db, user)
    patch = payload.model_dump(exclude_none=True)
    if "searchHistory" in patch:
        patch["searchHistory"] = _clean_history(patch["searchHistory"])
    d.update(patch)
    kv_put(db, f"prefs:{user.id}", json.dumps(d))
    return d


def _clean_history(lst: list[str]) -> list[str]:
    """Trim, drop blanks and repeats (first wins), cap: the palette shows
    half a dozen, the server keeps a little slack for whoever asks."""
    out: list[str] = []
    for s in lst:
        s = str(s).strip()[:80]
        if s and s not in out:
            out.append(s)
    return out[:10]


@router.post("/settings/clear_match_cache")
def clear_match_cache(user: User = Depends(require_user),
                      db: Session = Depends(get_session)):
    """Clears the TMDB matches cache: file libraries get searched from
    scratch again with the current patterns. Manual matches (tmdb:pin:…)
    are not touched."""
    r = db.exec(delete(KV).where(KV.key.like("tmdb:v2:%")))
    db.commit()
    return {"cleared": r.rowcount if hasattr(r, "rowcount") else 0}
