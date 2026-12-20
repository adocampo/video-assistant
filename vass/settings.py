"""Global settings (persisted in KV under a single key).

`pgsSubs` enables image subtitle burning (PGS): the cache stores the .sup as-is
(stream copy, no OCR) and the transcoder burns it in with ffmpeg's subtitles
filter (pgssub → libass bitmaps). It's hidden in Settings → System because PGS
burning makes playback more expensive.

`groupSync` (on by default): when playing in a group, the Web member doesn't
start until the external screens report playing/loading in HA. The Show takes
longer to buffer and without this the TV runs one step behind.

`tmdbApiKey`: TMDB key for the card of loose files (goes in Settings → System;
free at themoviedb.org). Empty = no card, the UI makes do with the file name.

`epgDays`: days of guide VASS stores ahead (Dispatcharr refresh). The real
ceiling is set by each source (some IPTV go up to the whole year); 365 are
~100k airings and ~40 MB per refresh, so the moderate default of 30 only goes
up if someone really looks far ahead.

`movieDetail`: how a movie's card opens when you click its cover.
"page" (default) = full screen with the fanart in the background, like the
series card; "popup" = the usual floating window.

`trailerAutoplay` (off by default): when on, a card with an available trailer
starts it by itself as the hero — EN MUDO, the autoplay policy of the
browsers; the overlay unmutes it. Off, the trailer only starts on the click
of its play button. Lives in Settings → Interface (it's pure presentation:
the server just carries the flag, the SPA obeys it).

`seerrUrl`/`seerrApiKey`: your Overseerr/Seerr for the «request» button on
TMDB cards (the series/movies you don't have yet). Empty = no button.

`omdbApiKey`: OMDb key (free at omdbapi.com) to also show the IMDb and Rotten
Tomatoes ratings on TMDB cards. Empty = TMDB only.

`haUrl`/`haToken`: Home Assistant URL and service PAT (the one that controls
players; not each login's personal PAT). Filled in at Settings → Home
Assistant and they override the VASS_HA_URL/VASS_HA_TOKEN variables, which
stay as a fallback for old deployments.

`teleEpgEnabled` (on by default): the teleonline national grid — the XMLTV
feed that gives plugin channels (RTVE fast ones included) episode-level
synopses and «Next airings». Off, every flow behaves as if it didn't exist.

`partRegex`/`cutRegex`/`junkRegex`: the guts of the title matcher, tunable
per deployment without touching code. The first marks which markers group
several files into one movie (pt1, CD2, Parte 1…); the second, where release
junk starts when searching TMDB («X.CD2.DVDRip…» is searched as «X»); the
third adds extra junk to the internal list. Empty each one, its internal
pattern is used. They apply hot to new searches (Settings → System).
"""
import json
import re

from sqlmodel import Session

from .db import KV
from .transcode import core as tcore

KEY = "setti…obal"
# part markers that group files of the same movie («parte/part» included: in
# «Sinsajo Parte 2» it's the official title verbatim)
PART_RX_DEFAULT = r"(?<![a-z0-9])(?:pt|cd|part(?:e)?|disco)\s*\.?\s*(\d{1,2})\b"
# cut of the name as far as TMDB is concerned: from here on only release junk
# remains; «parte» does NOT go in (it can be an official title)
CUT_RX_DEFAULT = r"(?<![a-z0-9])(?:pt|cd|disco|disk)\s*\.?\s*\d{1,2}\b.*$"
DEFAULTS = {"pgsSubs": False, "groupSync": True, "tmdbApiKey": "",
            "teleEpgEnabled": True,
            "epgDays": 30, "epgRefreshMins": 30, "movieDetail": "page",
            "trailerAutoplay": False,
            "seerrUrl": "", "seerrApiKey": "", "omdbApiKey": "",
            "haUrl": "", "haToken": "",
            "partRegex": PART_RX_DEFAULT, "cutRegex": CUT_RX_DEFAULT,
            "junkRegex": ""}
# margins of the numeric settings (min, max) when saving
INT_RANGES = {"epgDays": (1, 365), "epgRefreshMins": (5, 1440)}
# settings that must compile as a regular expression
REGEX_KEYS = {"partRegex": "part marker", "cutRegex": "junk cut",
              "junkRegex": "extra junk"}

_cur = dict(DEFAULTS)


def current() -> dict:
    """In-memory value (transcode/preheat read it without touching the DB)."""
    return dict(_cur)


def _apply(cfg: dict) -> None:
    tcore.PGS["enabled"] = bool(cfg.get("pgsSubs"))


def load(db: Session) -> dict:
    global _cur
    cfg = dict(DEFAULTS)
    r = db.get(KV, KEY)
    if r:
        try:
            cfg.update(json.loads(r.value))
        except ValueError:
            pass
    _cur = cfg
    _apply(cfg)
    return dict(cfg)


def save(db: Session, patch: dict) -> dict:
    global _cur
    cfg = load(db)
    for k in DEFAULTS:
        if k in patch:
            # each setting is saved with the type of its default (bool, int, str…)
            default = DEFAULTS[k]
            val = patch[k]
            if isinstance(default, bool):
                cfg[k] = bool(val)
            elif isinstance(default, int):
                try:
                    lo, hi = INT_RANGES.get(k, (1, 10 ** 9))
                    cfg[k] = min(hi, max(lo, int(val)))
                except (TypeError, ValueError):
                    pass
            else:
                cfg[k] = str(val or "")
    if cfg.get("movieDetail") not in ("page", "popup"):
        cfg["movieDetail"] = DEFAULTS["movieDetail"]
    for k, label in REGEX_KEYS.items():
        if cfg.get(k):
            try:
                re.compile(cfg[k])
            except re.error as e:
                raise ValueError(f"invalid {label} regex: {e}")
    v = json.dumps(cfg)
    r = db.get(KV, KEY)
    if r:
        r.value = v
    else:
        db.add(KV(key=KEY, value=v))
    db.commit()
    _cur = cfg
    _apply(cfg)
    return dict(cfg)
