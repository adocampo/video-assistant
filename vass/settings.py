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

The hero of the fichas (Settings → Interface, owner 21-dic: independent
switches, not one choice):

`heroAuto` — what the hero plays by itself when a card opens: "off"
nothing (fanart only — also the universal answer when the preferred thing
is missing and the fallback is off), "trailer" the trailer rolls as the
hero, "theme" the show's theme song (the iTunes preview the core finds,
see metadata.theme_song) plays ONCE over the static backdrop, no loop.
The trailer and the tune are mutually exclusive in the UI: turning one
switch on turns the other off.

`heroTrailerSound` / `heroThemeSound` — the trailer / the tune start WITH
sound whenever they intervene on their own (autoplay included, fallback
included). Opening a card is a user gesture, so after a click the browsers
allow it; on a direct load/F5 they don't, so the honest start there is
muted with an invite to unmute. Pure presentation: the server just carries
the values, the SPA obeys them.

`heroFallback` — when the preferred thing isn't available the hero tries
THE OTHER one with its own settings (tune asked for, no tune → the trailer
with the trailer's switches; trailer asked for, no trailer → the tune if
there is one). Off, a missing preferred thing just leaves the fanart.

The old `trailerAutoplay` key (the four modes, and the boolean before
them) still rides POSTs from old clients and old stored blobs: the server
migrates it to the switches — off→off, trailer_muted→trailer+sound off,
trailer_sound→trailer+sound on, theme→theme+sound on (true→trailer_muted,
false→off).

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
            "whereCountry": "ES",
            "teleEpgEnabled": True,
            "epgDays": 30, "epgRefreshMins": 30, "movieDetail": "page",
            "heroAuto": "off", "heroTrailerSound": False,
            "heroThemeSound": False, "heroFallback": False,
            "seerrUrl": "", "seerrApiKey": "", "omdbApiKey": "",
            "haUrl": "", "haToken": "",
            "partRegex": PART_RX_DEFAULT, "cutRegex": CUT_RX_DEFAULT,
            "junkRegex": ""}
# what the hero may autoplay by itself (see the module docstring)
HERO_AUTOS = ("off", "trailer", "theme")
# the old `trailerAutoplay` migrates into the switches (owner, 21-dic):
# mode → (heroAuto, heroTrailerSound, heroThemeSound)
HERO_LEGACY = {"off": ("off", False, False),
               "trailer_muted": ("trailer", False, False),
               "trailer_sound": ("trailer", True, False),
               "theme": ("theme", False, True)}
# margins of the numeric settings (min, max) when saving
INT_RANGES = {"epgDays": (1, 365), "epgRefreshMins": (5, 1440)}
# settings that must compile as a regular expression
REGEX_KEYS = {"partRegex": "part marker", "cutRegex": "junk cut",
              "junkRegex": "extra junk"}


def _hero_legacy(val) -> tuple:
    """The old `trailerAutoplay` value (the four modes, or the boolean that
    rode before them) as the new switches. Junk falls to the default, never
    to a crash."""
    if isinstance(val, bool):
        val = "trailer_muted" if val else "off"
    return HERO_LEGACY.get(str(val or "").strip(), HERO_LEGACY["off"])


def _hero_migrate(cfg: dict) -> dict:
    """Translate the old key into the switches and drop it. The new keys, if
    the blob already carries them, win over the translation."""
    if "trailerAutoplay" not in cfg:
        return cfg
    auto, tsound, thsound = _hero_legacy(cfg.pop("trailerAutoplay"))
    cfg.setdefault("heroAuto", auto)
    cfg.setdefault("heroTrailerSound", tsound)
    cfg.setdefault("heroThemeSound", thsound)
    return cfg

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
            # a blob saved before the switches may still carry the old
            # trailerAutoplay: migrate the STORED blob (the new keys inside
            # it, if any, win), then merge — the API never answers the old shape
            cfg.update(_hero_migrate(json.loads(r.value)))
        except ValueError:
            pass
    if cfg.get("heroAuto") not in HERO_AUTOS:
        cfg["heroAuto"] = DEFAULTS["heroAuto"]
    _cur = cfg
    _apply(cfg)
    return dict(cfg)


def save(db: Session, patch: dict) -> dict:
    global _cur
    cfg = load(db)
    patch = dict(patch)
    # the old value still rides POSTs from old clients: it translates into
    # the switches (new keys sent in the same request win over it)
    if "trailerAutoplay" in patch:
        auto, tsound, thsound = _hero_legacy(patch.pop("trailerAutoplay"))
        patch.setdefault("heroAuto", auto)
        patch.setdefault("heroTrailerSound", tsound)
        patch.setdefault("heroThemeSound", thsound)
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
    if cfg.get("heroAuto") not in HERO_AUTOS:
        cfg["heroAuto"] = DEFAULTS["heroAuto"]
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
