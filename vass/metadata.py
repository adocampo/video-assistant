"""Metadata providers for files (TMDB).

Without a metadata file next to the video there's no mystery beyond library
managers': parse the name (title, year, SxxExx, container folder as a series
hint) and ask TMDB. The result is cached in KV by path — the answer isn't
going to change — and with an empty API key the lookup returns match:null
and the UI makes do with the file name.

TMDB instead of TVDB/IMDB: open and free API, good coverage of series and
movies, and the images (poster/fanart/still) link directly from their CDN
without authentication. IMDB has no public API; TVDB demands an account.
"""
import json
import re
import time as _time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher

from .db import KV, kv_put
from . import settings

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p"

# release-naming junk: stripped before searching
_JUNK = re.compile(
    r"\b(1080p|2160p|720p|480p|360p|4k|x264|x265|h264|h265|hevc|av1|xvid|divx|"
    r"web[-.]?dl\d*|webrip|web[-.]?rip|bluray|bdrip|brrip|dvdrip|hdtv|hdcam|hdrip|"
    r"remux|remastered|remaster|extended|directors?.?cut|proper|repack|"
    r"aac\d?(\.\d)?|ac3|eac3|dts(?:[-.]?hd)?|truehd|atmos|ddp?\d?(\.\d)?|"
    r"multi|dual|inglés|espanol|español|lat|castellano|esp\b|versi[oó]n|"
    # leftovers we do see on the NAS: loose quality, parts, download sites
    r"sdtv|dvds?cr|telesync|telesine|camrip|workprint|unrated|uncut|converted|"
    r"m\d{3,4}p?|brm\d{3,4}|subs?|final[\s.]*alternativo|"
    r"v[\s.]*extendida|extendida|subtitulada?|alternativo|"
    r"www|pct\d*\w*|hdo|mbaro|sadpanda|microhd|latino|org|sample|"
    r"[\w-]+\.(com|net|org|es))\b"
    r"[\s._-]*", re.I)
# group tags like «@cinepalomitas»: always out
_AT = re.compile(r"@[\w.-]+")
_EP = re.compile(r"\b[sS](\d{1,2})[eE](\d{1,2})\b")
_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
# folders that name a season, not a series: searching must skip them
_SEASON_DIR = re.compile(r"(season|staffel|temporada)\s*\d+|^\d{1,2}$", re.I)
# bracketed/parenthesized groups: [FILMN WEB-DL 1080p ...], (2022), [HDO]
_BRACKET = re.compile(r"\[[^\]]*\]|\([^)]*\)")
# loose season leftovers after cleaning: «Black Snow S01», «Temporada 3»
_SEASON_TOKEN = re.compile(r"\b(?:[sS](?:eason)?\s*\d{1,2}|[tT]emporada\s*\d{1,2})\b")


# plausible years: «Blade Runner 2049» isn't from 2049
_MAX_YEAR = __import__("datetime").date.today().year + 1


def _pick_year(s: str) -> int | None:
    """Year in the name: if it's in parentheses it's almost always the
    release year and it rules («Wonder Woman 1984 (2020)» is from 2020);
    otherwise the first plausible year (1880..tomorrow), which rules out the
    2049s some titles carry inside the name."""
    for m in re.finditer(r"\((\d{4})\)", s):
        y = int(m.group(1))
        if 1880 <= y <= _MAX_YEAR:
            return y
    for m in _YEAR.finditer(s):
        y = int(m.group(1))
        if 1880 <= y <= _MAX_YEAR:
            return y
    return None


def _strip_year(s: str) -> str:
    """Year out as far as the query is concerned, but only if it's a real
    year: «Blade Runner 2049» must be kept whole."""
    return _YEAR.sub(lambda m: " " if 1880 <= int(m.group(1)) <= _MAX_YEAR
                     else m.group(0), s)


_UJ_CACHE: dict = {}


def _user_junk_rx():
    """Extra junk from Settings (release groups, qualities…) that each
    deployment adds without touching code; empty or broken = nothing."""
    pat = (settings.current().get("junkRegex") or "").strip()
    if not pat:
        return None
    rx = _UJ_CACHE.get(pat, False)
    if rx is False:
        try:
            rx = re.compile(pat, re.I)
        except re.error:
            rx = None
        _UJ_CACHE[pat] = rx
    return rx


def _clean(s: str) -> str:
    """From dirty name to TMDB query: year out, groups in parentheses/
    brackets, release junk and season leftovers out."""
    s = _strip_year(s)
    s = _BRACKET.sub(" ", s)
    s = _AT.sub(" ", s)
    s = _JUNK.sub(" ", s)
    uj = _user_junk_rx()
    if uj:
        s = uj.sub(" ", s)
    s = _SEASON_TOKEN.sub(" ", s)
    # «RedadaAsesina10980»: digit tails glued to letters out, and I split
    # camelCase titles glued together («Redada Asesina»)
    s = re.sub(r"(?<=[a-z])\d{4,}\b", " ", s, flags=re.I)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -–—()[]")


def parse_name(path: str) -> dict:
    """From the relative path inside the source to {title, year, season,
    episode, show_hint}. "The.Office.2005.S02E03.1080p.WEB-DL.mkv" →
    title The Office, year 2005, S2E3.

    For episodes it matters whether the title comes BEFORE the SxxExx (then
    it's the series: "The Office S02E03") or AFTER (then it's the episode
    title: "S02E03 - 100 Jahre", and the series lives in the folder)."""
    path = path.replace("\\", "/")
    name = path.rsplit("/", 1)[-1]
    parent = path.rsplit("/", 1)[0] if "/" in path else ""
    s = re.sub(r"\.[a-z0-9]{2,5}$", "", name, flags=re.I)
    season = episode = None
    title_is_show = True
    m = _EP.search(s)
    if m:
        season, episode = int(m.group(1)), int(m.group(2))
        before = s[:m.start()].strip(" ._-")
        title_is_show = bool(before)
        s = (before + " " + s[m.end():]).strip()
    s = s.replace(".", " ").replace("_", " ")
    year = _pick_year(s)
    if year is None:
        # many folders carry the year even when the file doesn't: «X (2012)/X.mkv»
        year = _pick_year(parent) if parent else None
    return {"title": _clean(s), "year": year, "season": season,
            "episode": episode, "show_hint": parent,
            "title_is_show": title_is_show}


def _lang_chain(lang: str) -> str:
    """TMDB accepts a comma-separated language chain and returns the first
    one with data: Spanish if it exists, English otherwise. A weird or empty
    code always ends up in English."""
    base = (lang or "").split("-")[0].lower()
    return base if base and base != "en" else "en"


_MONTHS_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
              "agosto", "septiembre", "octubre", "noviembre", "diciembre")
_MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December")


def tmdb_date(raw: object, lang: str = "en") -> str:
    """A TMDB date written the way the user's language reads dates, at the
    precision TMDB actually has: «16 de marzo de 2027» when the day is
    known, «marzo de 2027» when it stops at the month, «2027» when it never
    leaves the year. TMDB disguises a year it couldn't refine as January
    1st, so a 01-01 is the year alone — inventing «1 de enero» would be a
    date nobody knows. Spanish joins with «de», English needs no
    preposition; any other language rides the English pattern (same deal as
    the TMDB language chain). Garbage comes back empty and the caller
    decides what to say instead."""
    s = str(raw or "").strip()
    if len(s) < 4 or not s[:4].isdigit():
        return ""
    year = s[:4]
    parts = s.split("-")
    month = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    day = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    if not 1 <= month <= 12:
        return year
    if month == 1 and day == 1:
        return year
    es = (lang or "").split("-")[0].lower() == "es"
    names = _MONTHS_ES if es else _MONTHS_EN
    if not day:
        return f"{names[month - 1]} de {year}" if es else f"{names[month - 1]} {year}"
    return (f"{day} de {names[month - 1]} de {year}" if es
            else f"{names[month - 1]} {day}, {year}")


def _tmdb(path: str, params: dict, lang: str = "en") -> dict:
    key = settings.current().get("tmdbApiKey") or ""
    q = urllib.parse.urlencode({"api_key": key, "language": _lang_chain(lang),
                                **params})
    req = urllib.request.Request(f"{TMDB_API}{path}?{q}",
                                 headers={"Accept": "application/json"})
    # TMDB rate-limits in bursts (429) and sometimes throws a passing 503:
    # an external card fires several calls together and the first visit
    # failed leaving the screen empty. Short retries before giving up.
    last: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
            _time.sleep(0.8 * (attempt + 1))
        except OSError as e:  # timeouts and company
            last = e
            _time.sleep(0.8 * (attempt + 1))
    raise last


def _img(p: str, size: str) -> str:
    return f"{TMDB_IMG}/{size}{p}" if p else ""


def search_group(q: str, lang: str = "es", limit: int = 8) -> list[dict]:
    """TMDB title search for the «you don't have it» group of the global
    search: movies + series in the compact shape the SPA routes straight to
    /tmdb/:kind/:id (poster, year, tmdb_id) without a second call. One
    /search/multi call carries both kinds — the search waits for it and two
    sequential calls would double the wait for nothing. The localized title
    comes in the user's language AND the original travels with it: the
    dedupe against the libraries needs it — a Plex titled «Sonic 3: La
    película» is «Sonic the Hedgehog 3» at TMDB, and painted titles never
    match painted titles."""
    res = (_tmdb("/search/multi", {"query": q}, lang) or {}).get("results") or []
    movies, shows = [], []
    seen_m, seen_t = 0, 0
    for m in res:
        mt = m.get("media_type")
        if mt == "movie" and seen_m < limit:
            seen_m += 1
            movies.append({"group": "tmdb", "kind": "movie",
                           "tmdb_id": m.get("id"),
                           "title": m.get("title") or m.get("original_title") or "",
                           "original_title": m.get("original_title") or "",
                           "year": (m.get("release_date") or "")[:4] or None,
                           "poster": _img(m.get("poster_path"), "w185")})
        elif mt == "tv" and seen_t < limit:
            seen_t += 1
            shows.append({"group": "tmdb", "kind": "tv",
                          "tmdb_id": m.get("id"),
                          "title": m.get("name") or m.get("original_name") or "",
                          "original_title": m.get("original_name") or "",
                          "year": (m.get("first_air_date") or "")[:4] or None,
                          "poster": _img(m.get("poster_path"), "w185")})
    return movies + shows


def _title_keys(item: dict) -> set[str]:
    """The normalized titles that identify a card: its own, its original
    (Plex says originalTitle, TMDB says original_title) and its show when
    it's an episode. Bracketed junk comes off first: «Sonic the Hedgehog 3
    [MULTI-SUB]» is just «Sonic the Hedgehog 3»."""
    out = set()
    for raw in (item.get("title"), item.get("originalTitle"),
                item.get("original_title"), item.get("grandparentTitle")):
        s = str(raw or "").strip()
        if s:
            out.add(_norm(_BRACKET.sub(" ", s)))
    return {k for k in out if k}


def dedupe_tmdb(tmdb_items: list[dict], local_items: list[dict]) -> list[dict]:
    """Drop from the TMDB group what the libraries already have, before it
    reaches the screen. The rule is deliberately conservative: same kind
    (movie↔movie, tv↔show/episode), the year exactly equal, and one of the
    normalized titles equal — original against original, translated against
    translated, since «Sonic 3: La película» never matches «Sonic the
    Hedgehog 3» painted but their originals do. When in doubt (no year, no
    match) the card stays: a duplicate hurts less than hiding something you
    don't have and would want to request."""
    mine: dict[str, dict[str, set]] = {}   # kind → year → titles
    for it in local_items:
        k = it.get("kind")
        cls = "movie" if k == "movie" else "tv" if k in ("show", "episode") else None
        if not cls:
            continue
        year = str(it.get("year") or "").strip()[:4]
        if not year:
            continue
        mine.setdefault(cls, {}).setdefault(year, set()).update(_title_keys(it))
    out = []
    for t in tmdb_items:
        year = str(t.get("year") or "").strip()[:4]
        titles = _title_keys(t)
        same_year = mine.get(t.get("kind") or "", {}).get(year, set()) if year else set()
        if not (titles & same_year):
            out.append(t)
    return out


def _cast(d: dict) -> list:
    """Cast (the 12 with the most screen time) from a detail with credits
    added via append_to_response; with its photo to display in the card and
    the TMDB person id, so a face can open the actor's own card without a
    name search (the id travels cached with the match)."""
    return [{"name": c.get("name"), "role": c.get("character") or "",
             "thumb": _img(c.get("profile_path"), "w185"),
             "tmdb_person_id": c.get("id")}
            for c in ((d.get("credits") or {}).get("cast") or [])[:12]]


def _movie_detail(id_: int, lang: str = "en") -> dict:
    d = _tmdb(f"/movie/{id_}", {"append_to_response": "credits"}, lang)
    return {"type": "movie", "tmdb_id": id_, "title": d.get("title"),
            "year": (d.get("release_date") or "")[:4] or None,
            "genres": [g["name"] for g in (d.get("genres") or [])],
            "overview": d.get("overview") or "",
            "rating": d.get("vote_average"),
            "cast": _cast(d),
            "poster": _img(d.get("poster_path"), "w500"),
            "backdrop": _img(d.get("backdrop_path"), "w1280")}


def _tv_detail(id_: int, season=None, episode=None, lang: str = "en") -> dict:
    d = _tmdb(f"/tv/{id_}", {"append_to_response": "credits"}, lang)
    out = {"type": "tv", "tmdb_id": id_, "title": d.get("name"),
           "year": (d.get("first_air_date") or "")[:4] or None,
           "genres": [g["name"] for g in (d.get("genres") or [])],
           "overview": d.get("overview") or "",
           "rating": d.get("vote_average"),
           "cast": _cast(d),
           "poster": _img(d.get("poster_path"), "w500"),
           "backdrop": _img(d.get("backdrop_path"), "w1280")}
    if season is not None and episode is not None:
        try:
            e = _tmdb(f"/tv/{id_}/season/{season}/episode/{episode}", {}, lang)
            out.update({"type": "episode", "episode_title": e.get("name"),
                        "overview": e.get("overview") or out["overview"],
                        "season": season, "episode": episode,
                        "still": _img(e.get("still_path"), "w780")})
        except Exception:
            out.update({"season": season, "episode": episode})
    return out


def _tv_candidates(p: dict) -> list:
    """Where to fish the series name from, in order: the file's title if it
    opens with it ("Black Snow S01E01"), and if not or it doesn't stick,
    the folders from inside out discarding the ones that are seasons."""
    cands = []
    if p.get("title_is_show") and len(p["title"]) >= 3:
        cands.append(p["title"])
    for seg in reversed((p["show_hint"] or "").split("/")):
        seg = _clean(seg)
        if len(seg) >= 3 and not _SEASON_DIR.fullmatch(seg):
            cands.append(seg)
    return cands


_ROMANS = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
           "vii": "7", "viii": "8", "ix": "9", "x": "10"}


def _norm(s: str) -> str:
    """lowercase, no accents or symbols: for comparing titles. Loose roman
    numerals become digits (on both sides of the comparison, so it can't
    invent lookalikes): «Clerks 2» is «Clerks II»."""
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(_ROMANS.get(w, w) for w in s.split())


# empties that identify nothing: they mustn't inflate similarity
# («Leyendas de Pasión» isn't «Leyendas de Hidros» for sharing «de»)
_STOP = {"el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "de",
         "del", "al", "en", "y", "o", "a", "que", "for", "the", "of", "and",
         "in", "on", "at", "le", "les", "des", "du", "der", "den", "das",
         "by", "con", "with"}


def _similar(q: str, t: str) -> float:
    """What share of the query's words appear in the found title — and
    vice versa: «Nadie» isn't «La vida de Nadie» no matter how much it
    contains it, so we ask for similarity in both directions.
    Also compares without spaces: «Hog Father» (split camelCase) is
    «Hogfather» to TMDB."""
    qt = {w for w in _norm(q).split() if w not in _STOP}
    tt = {w for w in _norm(t).split() if w not in _STOP}
    if not qt:
        return 1.0
    inter = len(qt & tt)
    tok = min(inter / len(qt), inter / len(tt) if tt else 1.0)
    # glued, exact: «Hog Father» (split camelCase) is «Hogfather» to TMDB.
    # Equality only: if we accepted fragments, «Terry» would fit «Scary Terry»
    joined = 1.0 if qt and \
        _norm(q).replace(" ", "") == _norm(t).replace(" ", "") else 0.0
    best = max(tok, joined)
    if inter == 0 and len(qt) == len(tt) == 1:
        # single-word titles: TMDB localises them by a letter or two
        # («Celular» is «Cellular» there) and word sets are blind to that —
        # ask the strings themselves. The year guard in _convincing keeps
        # the near-homonyms that carry a different year out.
        best = max(best, SequenceMatcher(None, next(iter(qt)),
                                         next(iter(tt))).ratio())
    return best


def _score(x: dict, year: int | None) -> int:
    """Ballot for a search result: poster and close year count. An exact
    year counts more than an approximate one: otherwise «Los juegos del
    hambre (2012)» would lose to «Catching Fire (2013)» on popularity."""
    s = 1 if x.get("poster_path") else 0
    ry = ((x.get("release_date") or x.get("first_air_date") or "")[:4])
    if year and ry:
        if int(ry) == year:
            s += 3
        elif abs(int(ry) - year) <= 1:
            s += 1
    return s


def _convincing(x: dict, p: dict) -> bool:
    """TMDB is fuzzy and homonyms let wrong posters slip in: don't accept
    anything that doesn't resemble what was asked (against the title here or
    the original one, since «London Has Fallen» arrives as «Londres ha
    caído») nor a skewed year if the name carried one."""
    sim = max(_similar(p["title"], x.get("title") or ""),
              _similar(p["title"], x.get("original_title") or ""))
    if sim < 0.6:
        return False
    ry = (x.get("release_date") or "")[:4]
    if p["year"] and ry and abs(int(ry) - p["year"]) > 1:
        return False
    return True


def _tv_lookup(p: dict, lang: str) -> dict:
    """Direct search on the TV side (series and miniseries). When the card
    is seen in one language the search is also tried in the other: Netflix
    Spain sells «A Good Girl's Guide to Murder» as «Asesinato para
    principiantes», and TMDB only finds that alt title in its own language
    (the owner's ficha, 27-dic). The year is never a hard filter here:
    Netflix dates a series by its newest season, TMDB by the first — the
    score and the popularity pick, not the calendar."""
    def good_from(l: str) -> list:
        tv = (_tmdb("/search/tv", {"query": p["title"]}, l) or {}).get("results") or []
        return [x for x in tv
                if max(_similar(p["title"], x.get("name") or ""),
                       _similar(p["title"], x.get("original_name") or "")) >= 0.6]
    good = good_from(lang)
    if not good:
        other = "en" if _lang_chain(lang) == "es" else "es"
        good = good_from(other)
    if good:
        best = max(good, key=lambda x: (_score(x, p["year"]),
                                        x.get("popularity") or 0.0))
        return {"match": _tv_detail(best["id"], lang=lang)}
    return {"match": None}


def _lookup_fresh(p: dict, lang: str = "en", kind: str | None = None) -> dict:
    """TMDB cold: first reasonable lead from the search. `kind` ('movie' or
    'tv') narrows the shot when we already know what it is (VOD catalog)."""
    if p["season"] is not None:
        for q in _tv_candidates(p):
            res = (_tmdb("/search/tv", {"query": q}, lang) or {}).get("results") or []
            if res:
                return {"match": _tv_detail(res[0]["id"], p["season"],
                                             p["episode"], lang)}
        return {"match": None}
    if not p["title"]:
        return {"match": None}
    if kind == "tv":
        return _tv_lookup(p, lang)
    # query batches: with the year from the name, without it (sometimes it's
    # the country's broadcast year), without grammatical empties («Irreversible
    # by» isn't found even by TMDB) and glued in case camelCase split a title
    # TMDB knows together («Hog Father» → «Hogfather»)
    tries = [p["title"]]
    sw = " ".join(w for w in p["title"].split()
                  if w.lower() not in _STOP)
    if sw and sw != p["title"]:
        tries.append(sw)
    if " " in p["title"]:
        tries.append(p["title"].replace(" ", ""))
    res: list = []
    for t in tries:
        res = []
        if p["year"]:
            res = (_tmdb("/search/movie", {"query": t, "year": p["year"]},
                         lang) or {}).get("results") or []
        if not res:
            res = (_tmdb("/search/movie", {"query": t}, lang) or {}).get("results") or []
        if not res:
            continue
        # the first isn't always the good one, nor even the first of the
        # batch: TMDB answers junk to «Irreversible by» and we have to keep
        # trying variants. We cross with the other language (Spanish↔English)
        # and mix the leads: a «Leyendas de Pasión» file seen in English
        # will never look like «Legends of the Fall», «Nadie» only resembles
        # «Nobody» in Spanish, and the Korean «A tale of two sisters» only
        # exists in English (its original is «장화, 홍련»). Among the ones
        # that convince we score poster, year and — for homonyms — popularity
        other = "en" if _lang_chain(lang) == "es" else "es"
        extra = []
        if p["year"]:
            extra = (_tmdb("/search/movie", {"query": t, "year": p["year"]},
                           other) or {}).get("results") or []
        if not extra:
            extra = (_tmdb("/search/movie", {"query": t},
                           other) or {}).get("results") or []
        good: dict = {}
        for x in list(res) + extra:
            if _convincing(x, p):
                good[x["id"]] = x
        if good:
            best = max(good.values(),
                       key=lambda x: (_score(x, p["year"]),
                                     x.get("popularity") or 0.0))
            return {"match": _movie_detail(best["id"], lang)}
    # junk left that the cleaning doesn't know: trim the title from the
    # right (word by word) and demand similarity so we don't match skewed.
    # Never down to a single word: «Terry» would match any movie called
    # «Terry»
    toks = p["title"].split()
    for i in range(len(toks) - 1, 1, -1):
        q2 = " ".join(toks[:i])
        if len(q2) < 4:
            break
        res = (_tmdb("/search/movie", {"query": q2}, lang) or {}).get("results") or []
        other = "en" if _lang_chain(lang) == "es" else "es"
        res += (_tmdb("/search/movie", {"query": q2},
                      other) or {}).get("results") or []
        # similarity is also measured against the original title: in Spanish
        # «The Fantastic Four» comes out as «Los 4 Fantásticos» and against
        # the translated one it would never resemble
        good: dict = {}
        for x in res:
            if _convincing(x, dict(p, title=q2)):
                good[x["id"]] = x
        if good:
            best = max(good.values(),
                       key=lambda x: (_score(x, p["year"]),
                                     x.get("popularity") or 0.0))
            ry = (best.get("release_date") or "")[:4]
            if not (p["year"] and ry and abs(int(ry) - p["year"]) > 2):
                return {"match": _movie_detail(best["id"], lang)}
    # miniseries and specials live on the TV side (Going Postal…): without
    # this they stay without poster even though TMDB has them. If we already
    # knew it was a movie, we don't try: TV homonyms steal posters
    if kind == "movie":
        return {"match": None}
    return _tv_lookup(p, lang)


def tmdb_configured() -> bool:
    return bool((settings.current().get("tmdbApiKey") or ""))


# where-to-watch: the packages TMDB publishes, in the order a viewer reads
# them (your subscription first, then free, then the pay-per-view shelf).
WHERE_PKGS = ("flatrate", "free", "ads", "buy")
WHERE_TTL = 24 * 3600.0     # catalogs rotate; a day is honest and cheap


def where_to_watch(db, kind: str, tmdb_id: int,
                   country: str = "ES") -> list[dict]:
    """Where one title streams in `country`: TMDB's watch/providers, flattened
    to [{provider_id, name, logo, pkg}] — one entry per provider, the first
    package wins (a Netflix flatrate isn't repeated under ads). Cached in KV
    a day: the answer is a shelf that moves slowly and the grids ask a lot.
    [] when TMDB doesn't know (a real answer, not a failure)."""
    if not tmdb_configured() or kind not in ("movie", "tv"):
        return []
    country = (country or "ES").strip().upper()[:2] or "ES"
    ck = f"tmdb:where:{kind}:{tmdb_id}:{country}"
    hit = _cache_get(db, ck)
    if hit and _time.time() - hit.get("ts", 0) < WHERE_TTL:
        return hit.get("services") or []
    d = _tmdb(f"/{kind}/{tmdb_id}/watch/providers", {}, "en")
    pack = ((d.get("results") or {}).get(country)
            or (d.get("results") or {}).get("US") or {})
    out, seen = [], set()
    for pkg in WHERE_PKGS:
        for p in pack.get(pkg) or []:
            pid = p.get("provider_id")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            logo = p.get("logo_path") or ""
            out.append({"provider_id": pid,
                        "name": p.get("provider_name") or str(pid),
                        "logo": (f"https://image.tmdb.org/t/p/original{logo}"
                                 if logo else ""),
                        "pkg": pkg})
    _cache_put(db, ck, {"ts": _time.time(), "services": out})
    return out


def _cache_get(db, key: str):
    r = db.get(KV, key)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    return None


def _cache_put(db, key: str, obj) -> None:
    kv_put(db, key, json.dumps(obj))


def tv_details(db, tmdb_id: int, lang: str = "en",
               force: bool = False) -> dict | None:
    """TMDB card of a series with its seasons (poster and synopsis of each
    one). Cached in KV: it's the most-repeated screen. `force` skips the
    cache (the preheater uses it to catch cancellations and status changes
    of already-stored cards)."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    # tv3: the card gained status, imdb_id and next/previous episodes; v3
    # adds the cast (so the airing card looks the same as the own-series one);
    # v4: the cast now carries the TMDB person id (clickable faces)
    ck = f"tmdb:tv4:{tmdb_id}:{lang}"
    hit = None if force else _cache_get(db, ck)
    if hit is not None:
        return hit
    # imdb_id doesn't come in the series header: it travels in external_ids
    # (append_to_response); we need it for IMDb/RT and for the link
    d = _tmdb(f"/tv/{tmdb_id}",
              {"append_to_response": "external_ids,credits"}, lang)
    imdb = (d.get("imdb_id")
            or (d.get("external_ids") or {}).get("imdb_id") or "")
    out = {
        "tmdb_id": tmdb_id,
        "title": d.get("name"),
        "original": d.get("original_name"),
        "year": (d.get("first_air_date") or "")[:4] or None,
        "genres": [g["name"] for g in (d.get("genres") or [])],
        "overview": d.get("overview") or "",
        "rating": d.get("vote_average"),
        "vote_count": d.get("vote_count"),
        "status": d.get("status"),
        "imdb_id": imdb,
        "cast": _cast(d),
        "creators": [c.get("name") for c in (d.get("created_by") or [])
                     if c.get("name")],
        "n_seasons": d.get("number_of_seasons"),
        "n_episodes": d.get("number_of_episodes"),
        "runtime": next(iter(d.get("episode_run_time") or []), None),
        "lang": (d.get("original_language") or "").upper(),
        "country": (d.get("origin_country") or [""])[0],
        # with this the UI tells «airing» from «waiting for season»:
        # live series without a next date = renewed but not yet premiered
        "next_ep": _ep_brief(d.get("next_episode_to_air")),
        "last_ep": _ep_brief(d.get("last_episode_to_air")),
        "poster": _img(d.get("poster_path"), "w500"),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
        "seasons": [
            {"season": s.get("season_number"), "title": s.get("name"),
             "overview": s.get("overview") or "",
             "poster": _img(s.get("poster_path"), "w300"),
             "air_date": s.get("air_date"),
             "episode_count": s.get("episode_count")}
            for s in (d.get("seasons") or [])
        ],
    }
    _cache_put(db, ck, out)
    return out


def tv_season(db, tmdb_id: int, season: int, lang: str = "en") -> dict | None:
    """TMDB season with synopsis, poster and episodes (still + synopsis)."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:tv:{tmdb_id}:s{season}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/tv/{tmdb_id}/season/{season}", {}, lang)
    out = {
        "season": season,
        "title": d.get("name"),
        "overview": d.get("overview") or "",
        "poster": _img(d.get("poster_path"), "w300"),
        "air_date": d.get("air_date"),
        "episodes": [
            {"episode": e.get("episode_number"), "title": e.get("name"),
             "overview": e.get("overview") or "",
             # valid still sizes on TMDB: w300, w780, original
             "still": _img(e.get("still_path"), "w780"),
             "air_date": e.get("air_date"),
             "runtime": e.get("runtime"),
             "rating": e.get("vote_average")}
            for e in (d.get("episodes") or [])
        ],
    }
    _cache_put(db, ck, out)
    return out


def _ep_brief(e: dict | None) -> dict | None:
    """Just enough of a next/previous episode for the series status."""
    if not e:
        return None
    return {"season": e.get("season_number"), "episode": e.get("episode_number"),
            "name": e.get("name") or "", "air_date": e.get("air_date") or ""}


def tv_episode(db, tmdb_id: int, season: int, episode: int,
               lang: str = "en") -> dict | None:
    """TMDB episode (title, synopsis, still) cached: the airing card asks
    for it once per episode and never asks again."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    ck = f"tmdb:ep:{tmdb_id}:s{season}e{episode}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    try:
        e = _tmdb(f"/tv/{tmdb_id}/season/{season}/episode/{episode}", {}, lang)
    except Exception:
        return None               # TMDB doesn't have it (or it fell): not cached
    out = {"season": season, "episode": episode,
           "title": e.get("name") or "", "overview": e.get("overview") or "",
           "still": _img(e.get("still_path"), "w780"),
           "air_date": e.get("air_date") or "",
           "rating": e.get("vote_average")}
    _cache_put(db, ck, out)
    return out


def movie_details(db, tmdb_id: int, lang: str = "en",
                  force: bool = False) -> dict | None:
    """TMDB card of a movie (the one a recommendation you don't own opens):
    normal card + the movies of its collection if it has one. `force` same
    as in tv_details: skips the cache."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    # mov2: the cast now carries the TMDB person id (clickable faces)
    ck = f"tmdb:mov2:{tmdb_id}:{lang}"
    hit = None if force else _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/movie/{tmdb_id}", {"append_to_response": "credits"}, lang)
    out = {
        "tmdb_id": tmdb_id,
        "title": d.get("title"),
        "original": d.get("original_title"),
        "year": (d.get("release_date") or "")[:4] or None,
        "genres": [g["name"] for g in (d.get("genres") or [])],
        "overview": d.get("overview") or "",
        "rating": d.get("vote_average"),
        "vote_count": d.get("vote_count"),
        "status": d.get("status"),
        "imdb_id": d.get("imdb_id") or "",
        "runtime": d.get("runtime"),
        "lang": (d.get("original_language") or "").upper(),
        "country": (d.get("production_countries") or [{}])[0].get(
            "production_country_iso_2", "") if d.get("production_countries") else "",
        "director": next((c.get("name") for c in (d.get("credits") or {}).get(
            "director") or [] if c.get("name")), ""),
        "cast": _cast(d),
        "poster": _img(d.get("poster_path"), "w500"),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
        "collection": None,
    }
    coll = d.get("belongs_to_collection") or {}
    if coll.get("id"):
        try:
            c = _tmdb(f"/collection/{coll['id']}", {}, lang)
            out["collection"] = {
                "name": c.get("name") or coll.get("name"),
                "parts": [{"tmdb_id": p["id"], "title": p.get("title"),
                           "year": (p.get("release_date") or "")[:4] or None,
                           "poster": _img(p.get("poster_path"), "w342")}
                          for p in (c.get("parts") or []) if p.get("poster_path")],
            }
        except Exception:
            out["collection"] = {"name": coll.get("name"), "parts": []}
    _cache_put(db, ck, out)
    return out


_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _rt_slug(title: str) -> str:
    """«American Horror Story!» → «american_horror_story»: the format of
    Rotten Tomatoes slugs (lowercase, no accents, non-alphanumeric to
    underscore)."""
    s = unicodedata.normalize("NFD", title.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def _rt_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _rt_obj(html: str, name: str) -> dict:
    """Pulls scorePercent and averageRating out of the JSON RT embeds in
    the page ({"criticsScore":{...}} / {"audienceScore":{...}})."""
    m = re.search(r'"%s":\{([^}]*)\}' % name, html)
    if not m:
        return {}
    body = m.group(1)
    out = {}
    sp = re.search(r'"scorePercent":"(\d+)%', body)
    ar = re.search(r'"averageRating":"([0-9.]+)"', body)
    if sp:
        out["score"] = int(sp.group(1))
    if ar:
        out["avg"] = ar.group(1)
    return out


def rt_rating(db, kind: str, tmdb_id: int, title: str, year) -> dict:
    """Rotten Tomatoes card when OMDb doesn't bring it (RT only has it for
    title media). RT has no public API: scraping it is. The slug is deduced
    from the title (movies carry the year to disambiguate) and the page is
    verified by title before trusting it. Returns Tomatometer (`score`),
    average of the reviews (`avg`, out of 10), Palomimeter (`aud`) and the
    `url` — the seasons hang off it. Cached 7 days; if there's no match,
    empty dict and the card comes out without the chip."""
    ck = f"rt:{kind}:{tmdb_id}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    out: dict = {}
    base = _rt_slug(title or "")
    cands = ([f"{base}_{year}", base] if kind != "tv" and year
             else [base] if base else [])
    path = "tv" if kind == "tv" else "m"
    want = _rt_norm(title or "")
    for slug in cands:
        url = f"https://www.rottentomatoes.com/{path}/{slug}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                html, url = r.read().decode("utf-8", "replace"), r.geturl()
        except Exception:
            continue
        m = re.search(r"<title>([^<]*)", html)
        if not m or not _rt_norm(m.group(1)).startswith(want):
            continue                       # slug taken by another title
        crit = _rt_obj(html, "criticsScore")
        aud = _rt_obj(html, "audienceScore")
        if crit.get("score"):
            out = {"score": f"{crit['score']}%", "url": url}
            if crit.get("avg"):
                out["avg"] = crit["avg"]
            if aud.get("score"):
                out["aud"] = f"{aud['score']}%"
        break
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def rt_season(db, tmdb_id: int, series_url: str, season: int) -> dict:
    """Tomatometer and Palomimeter of a season: they hang off the series'
    page ({url}/s07). Like the rest, minimal verification and a week of
    cache; if RT doesn't have it, empty."""
    ck = f"rt:tv:{tmdb_id}:s{season}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    out: dict = {}
    try:
        req = urllib.request.Request(f"{series_url}/s{season:02d}",
                                     headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read().decode("utf-8", "replace")
        crit = _rt_obj(html, "criticsScore")
        aud = _rt_obj(html, "audienceScore")
        if crit.get("score"):
            out["tomato"] = crit["score"]
        if crit.get("avg"):
            out["avg"] = crit["avg"]
        if aud.get("score"):
            out["pop"] = aud["score"]
    except Exception:
        pass
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def external_ratings(db, imdb_id: str) -> dict:
    """IMDb and Rotten Tomatoes ratings via OMDb (TMDB's public API doesn't
    give them). Without an OMDb key or without imdb_id, only TMDB: the UI
    makes do with what's there. Cached 7 days: OMDb is 1000 calls/day."""
    out: dict = {}
    key = (settings.current().get("omdbApiKey") or "").strip()
    if not (key and imdb_id):
        return out
    ck = f"omdb:{imdb_id}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - 7 * 86400:
        return hit["data"]
    try:
        import json as _json
        import urllib.request
        url = (f"https://www.omdbapi.com/?i={imdb_id}&apikey={key}")
        with urllib.request.urlopen(url, timeout=10) as r:
            d = _json.loads(r.read().decode())
        if d.get("Response") == "True":
            if d.get("imdbRating") not in (None, "N/A", "not found"):
                out["imdb"] = {"score": d["imdbRating"],
                               "votes": d.get("imdbVotes") or ""}
            for x in d.get("Ratings") or []:
                if x.get("Source") == "Rotten Tomatoes":
                    out["rt"] = {"score": x.get("Value") or ""}
    except Exception:
        pass
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


# a catalog title sometimes wears a locale tail («Miss Marple ES», «Show EN»):
# TMDB doesn't know it and the search dies on the token. Only tried when the
# raw title found nothing — a real title ending in one of these words is
# never shrunk before its time.
_LOCALE_TAIL = re.compile(r"\s*[-–]?\s*\b(es|en|lat|br|de|fr|it|pt|mx|ar)\b\s*$",
                          re.I)


def resolve_title(db, title: str, year=None, kind: str = "",
                  lang: str = "en") -> dict | None:
    """Resolve a card whose source ships no external ids (a plugin catalog
    rarely publishes any) against TMDB by title + year — the same similarity
    rules the palette dedupes the libraries with: normalized titles that
    resemble each other and a year that agrees or sits one step away. So a
    «Nosferatu» of 1979 doesn't dress up as the 2024 one, and a vlog called
    «Nadie» doesn't hang off the movie. Returns {tmdb_id, kind} or None; the
    negative is cached too: if TMDB doesn't know it, we don't hammer it on
    every visit."""
    if not tmdb_configured() or not (title or "").strip():
        return None
    lang = _lang_chain(lang)
    y = str(year or "").strip()[:4]
    kind = kind if kind in ("movie", "tv") else ""
    ck = f"tmdb:title:{lang}:{_norm(title)}:{y}:{kind}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit.get("hit")
    tries = [title.strip()]
    stripped = _LOCALE_TAIL.sub("", tries[0]).strip()
    if stripped and stripped != tries[0]:
        tries.append(stripped)
    res = None
    try:
        for t in tries:
            p = {"title": t, "year": int(y) if y.isdigit() else None,
                 "season": None, "episode": None}
            m = _lookup_fresh(p, lang, kind or None).get("match") or {}
            if m.get("tmdb_id"):
                res = {"tmdb_id": m["tmdb_id"],
                       "kind": "tv" if m.get("type") == "tv" else "movie"}
                break
    except Exception:
        return None                    # TMDB down: don't cache the error
    _cache_put(db, ck, {"hit": res})
    return res


def enrich(db, imdb: str = "", tmdb_id: int = 0, kind: str = "",
           lang: str = "en", title: str = "", year=None) -> dict | None:
    """TMDB material for a card whose origin isn't TMDB (plugins): from an
    IMDb id (or an already-known TMDB one) it resolves the TMDB id and
    gathers own rating, cast with photos, external ratings (OMDb) and
    related. A card without any external id (va-pluto ships none) is resolved
    by title + year instead — the core dresses every card, the plugin never
    has to know. None if there's no way to match it."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    if not tmdb_id:
        if imdb:
            d = _tmdb(f"/find/{imdb}", {"external_source": "imdb_id"}, lang)
            mv = next(iter(d.get("movie_results") or []), {})
            tv = next(iter(d.get("tv_results") or []), {})
            if mv.get("id"):
                tmdb_id, kind = mv["id"], "movie"
            elif tv.get("id"):
                tmdb_id, kind = tv["id"], "tv"
            else:
                return None
        elif title:
            hit = resolve_title(db, title, year, kind, lang)
            if not hit:
                return None
            tmdb_id = hit["tmdb_id"]
            kind = kind if kind in ("movie", "tv") else hit["kind"]
        else:
            return None
    kind = kind if kind in ("movie", "tv") else "movie"
    if kind == "tv":
        det = tv_details(db, tmdb_id, lang)
        recs = tv_recommendations(db, tmdb_id, lang)
    else:
        det = movie_details(db, tmdb_id, lang)
        recs = movie_recommendations(db, tmdb_id, lang)
    if not det:
        return None
    imdb = imdb or det.get("imdb_id") or ""
    out = {"tmdb_id": tmdb_id, "kind": kind, "imdb_id": imdb,
           "title": det.get("title"), "year": det.get("year"),
           "backdrop": det.get("backdrop") or "",
           "poster": det.get("poster") or "",
           "rating": det.get("rating"), "vote_count": det.get("vote_count"),
           "cast": det.get("cast") or [],
           "ratings": external_ratings(db, imdb),
           "recommendations": recs,
           # the tune the hero can wear (mode "theme"): the card asks for it
           # with the rest of the enrichment, so the SPA never hunts iTunes —
           # {} when nothing trustworthy matches (see theme_song)
           "theme_song": theme_song(db, det.get("title") or title,
                                    det.get("year") or year, kind)}
    if kind == "tv":
        # the season structure rides too: a flat card matched to a real
        # series (La Promesa at RTVE: 977 episodes, no markers) gets its
        # seasons grouped by the house, following TMDB's own plan
        out["seasons"] = [
            {"season": s.get("season"), "title": s.get("title") or "",
             "episode_count": s.get("episode_count") or 0,
             "poster": s.get("poster") or "",
             "air_date": s.get("air_date") or ""}
            for s in (det.get("seasons") or [])
            if (s.get("season") or 0) >= 1 and (s.get("episode_count") or 0) > 0]
    return out


def tv_recommendations(db, tmdb_id: int, lang: str = "en") -> list:
    """«Related series» of the card, in the style of MA's Similares."""
    if not tmdb_configured():
        return []
    lang = _lang_chain(lang)
    ck = f"tmdb:tv:{tmdb_id}:recs:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/tv/{tmdb_id}/recommendations", {}, lang)
    out = [
        {"tmdb_id": r["id"], "title": r.get("name"),
         "year": (r.get("first_air_date") or "")[:4] or None,
         "poster": _img(r.get("poster_path"), "w342"),
         "rating": r.get("vote_average")}
        for r in (d.get("results") or []) if r.get("poster_path")
    ][:16]
    _cache_put(db, ck, out)
    return out


def movie_recommendations(db, tmdb_id: int, lang: str = "en") -> list:
    """«Related movies» of the card, same as for series."""
    if not tmdb_configured():
        return []
    lang = _lang_chain(lang)
    ck = f"tmdb:movie:{tmdb_id}:recs:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None:
        return hit
    d = _tmdb(f"/movie/{tmdb_id}/recommendations", {}, lang)
    out = [
        {"tmdb_id": r["id"], "title": r.get("title"),
         "year": (r.get("release_date") or "")[:4] or None,
         "poster": _img(r.get("poster_path"), "w342"),
         "rating": r.get("vote_average")}
        for r in (d.get("results") or []) if r.get("poster_path")
    ][:16]
    _cache_put(db, ck, out)
    return out


# ── trailers (the TMDB card can put a teaser on a screen via a plugin) ──────

_TRAILER_TTL = 86400   # a trailer gets published after the announcement; a day is plenty


def trailer_order(videos: list, lang: str = "en") -> list:
    """Every YouTube video of a TMDB list worth playing, in the house's
    priority order (YouTube only). The owner's order (20-dic): the trailer
    should speak the interface language when it can — official Trailer in
    the interface language first, then English, then any language (official
    wins inside each step, the house's old rule); Teaser before nothing,
    same three steps; and only then whatever YouTube brought. Videos without
    a language (TMDB sometimes omits it) live in the 'any language' step, so
    the old answers survive intact. The order is what the playability probe
    walks (see tmdb_trailer); pick_trailer is its first step.
    Pure: the endpoint and the tests share it."""
    yt = [v for v in (videos or [])
          if isinstance(v, dict) and v.get("site") == "YouTube" and v.get("key")]
    want = (lang or "en")[:2].lower() or "en"

    def vlang(v):
        return (v.get("iso_639_1") or "").lower()[:2]

    def official_first(vs):
        return sorted(vs, key=lambda v: not v.get("official"))

    out, seen = [], set()

    def take(vs):
        for v in vs:
            if v["key"] not in seen:
                seen.add(v["key"])
                out.append({"yt": v["key"], "name": v.get("name") or ""})

    for type_ in ("Trailer", "Teaser"):
        typed = [v for v in yt if v.get("type") == type_]
        for step in (official_first([v for v in typed
                                     if vlang(v) == want and v.get("official")]),
                     official_first([v for v in typed if vlang(v) == "en"]),
                     official_first(typed)):
            take(step)
    take(yt)
    return out


def pick_trailer(videos: list, lang: str = "en") -> dict:
    """The first candidate of trailer_order — the old answer, kept pure and
    tested on its own; tmdb_trailer walks the whole order through the probe."""
    order = trailer_order(videos, lang)
    return order[0] if order else {}


# ── the playability probe (age-restricted trailers are a dead button) ────────
#
# Live probe (21-dic, «Madrid, 1987» = movie 84308, key 9SlxD4ZOXxc): TMDB
# happily lists a trailer YouTube only plays for logged-in adults — the
# embed shows the «Este contenido tiene restricción de edad» wall. oEmbed
# does NOT see it (200 for the restricted key too). What does see it is the
# watch page itself: GET /watch?v=KEY with a browser User-Agent (~98 KB,
# gzipped) carries "playabilityStatus":{"status":"..."} — OK for everyone,
# LOGIN_REQUIRED / AGE_CHECK_REQUIRED / UNPLAYABLE / ERROR for the walls.
# The probe is a decoration: a short timeout, and a network hiccup is NOT a
# verdict (None) — the caller keeps such keys as a last resort so YouTube
# being grumpy never caches a card into "no trailer".

_YT_WATCH = "https://www.youtube.com/watch?v={}"
_YT_PROBE_TIMEOUT = 6
_YT_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_PLAYABILITY = re.compile(rb'"playabilityStatus":\s*\{\s*"status":\s*"([A-Z_]+)"')


def _yt_watch_page(key: str) -> bytes:
    req = urllib.request.Request(
        _YT_WATCH.format(key),
        headers={"User-Agent": _YT_BROWSER_UA, "Accept-Language": "en",
                 "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=_YT_PROBE_TIMEOUT) as r:
        raw = r.read()
    if raw[:2] == b"\x1f\x8b":          # gzip magic: YouTube gzips the page
        import gzip
        raw = gzip.decompress(raw)
    return raw


def _yt_playable(key: str):
    """True (status OK) / False (a wall: login, age, unplayable, error) /
    None (couldn't ask: network, timeout, or a page shape we don't read —
    never guess, never poison)."""
    try:
        raw = _yt_watch_page(key)
    except Exception:
        return None
    m = _PLAYABILITY.search(raw)
    return m.group(1) == b"OK" if m else None


def pick_playable_trailer(videos: list, lang: str = "en") -> dict:
    """The trailer to publish: the first candidate of trailer_order YouTube
    lets anyone play. A None probe (couldn't ask) doesn't kill the key — the
    first of those is the fallback, the old answer, so a grumpy YouTube
    never poisons the cache into "no trailer"; only walls do. Pure except
    for the probe itself, which the tests fake."""
    fallback = None
    for cand in trailer_order(videos, lang):
        ok = _yt_playable(cand["yt"])
        if ok is True:
            return cand
        if ok is None and fallback is None:
            fallback = cand
    return fallback or {}


def tmdb_trailer(db, kind: str, tmdb_id: int, lang: str = "en") -> dict:
    """The title's trailer on YouTube ({yt, name}, or {} when TMDB has none
    or every candidate is a wall), chosen for the interface language and
    PROBED for playability (see pick_playable_trailer): an age-restricted
    trailer is a broken button, and the card is better without one. Cached a
    day PER LANGUAGE, and what gets cached is the ANSWER with its candidates:
    the probe runs once per key per day, asking the same card twice is one
    TMDB round, and two interface languages can never poison each other.

    The live probe (20-dic, Abominable 431580) says TMDB /videos FILTERS by
    `language` — its default is en, so a Spanish trailer is invisible to an
    English call and the old single "en" fetch could never pick it. The
    candidates are therefore the merge of the interface language and
    English, the two languages the house's order cares about; a trailer in
    a third language rides along when it happens to be the interface's."""
    if kind not in ("movie", "tv") or not tmdb_configured():
        return {}
    want = (lang or "en")[:2].lower() or "en"
    # v4: the entry now carries the probed CHOICE, not just the candidates
    ck = f"tmdb:trailer:v4:{kind}:{tmdb_id}:{want}"
    hit = _cache_get(db, ck)
    if hit is not None and _time.time() - (hit.get("ts") or 0) < _TRAILER_TTL:
        return hit.get("chosen") or {}
    vids = _trailer_candidates(db, kind, tmdb_id, want)
    chosen = pick_playable_trailer(vids, want)
    _cache_put(db, ck, {"videos": vids, "chosen": chosen or None,
                        "ts": _time.time()})
    return chosen


def _trailer_candidates(db, kind: str, tmdb_id: int, want: str) -> list:
    """The videos pick_trailer gets to choose from: TMDB's /videos for the
    interface language plus the ones for English, merged and deduped by key
    (video names aren't localized, so one call per language is enough).
    The interface call dying doesn't kill the card — English alone is the
    old answer; only when nothing came back and a call did fail does the
    error ride on (the endpoint turns it into a 502, nothing gets cached)."""
    langs = ["en"] if want == "en" else [want, "en"]
    vids, seen, errs = [], set(), []
    for lg in langs:
        try:
            d = _tmdb(f"/{kind}/{tmdb_id}/videos", {}, lg)
        except Exception as e:
            errs.append(e)
            continue
        for v in d.get("results") or []:
            if isinstance(v, dict) and v.get("key") and v["key"] not in seen:
                seen.add(v["key"])
                vids.append({k: v.get(k) for k in ("key", "name", "type",
                                                   "official", "site",
                                                   "iso_639_1")})
    if errs and not vids:
        raise errs[0]
    return vids


# ── theme songs (the hero can wear the show's tune instead of a trailer) ─────
#
# The owner asked (20-dic) for the iTunes Search API's tvThemeSong /
# movieThemeSong media. The live probe before wiring says otherwise: the
# public endpoint REJECTS both values (`Invalid value(s) for key(s):
# [mediaType]`) — they belonged to the retired Search Partner API
# (search.apple.com/wea, connection dead). The closest the public API allows
# is a music search with the title. The first rule (20-dic) demanded the
# track's name BE the title, and that was too tight: official themes don't
# wear the title bare (21-dic, Doctor Who — verified live) — the real
# releases are «Doctor Who (Opening Theme)» on Doctor Who: Ghost Light
# (Original Television Soundtrack) and «Doctor Who (Original Theme from the
# TV Series...)» by the BBC Radiophonic Workshop. The house now compares
# the track name
# WITHOUT its noise (parentheticals/brackets and « - Theme»-style tails)
# against the title, and the soundtrack/theme signal in the track or the
# album still does the cover-filtering (Giuseppe Ottaviani, Nerf Herder,
# Parry Gripp stay out). Precise over eager: a wrong tune is worse than no
# tune — Melendi's «La promesa» is not the theme of La Promesa. When nothing
# passes, the card has no theme and the hero falls back to the trailer (the
# SPA's job, mode "theme").

_ITUNES_URL = "https://itunes.apple.com/search"
_THEME_TTL = 30 * 86400        # a found tune doesn't change by the week
_THEME_MISS_TTL = 7 * 86400    # a miss gets one more chance weekly
_THEME_SIGNAL = re.compile(
    r"music from|soundtrack|banda sonora|pista sonora|tema (?:de|principal)"
    r"|main title|theme (?:from|song|for)|original (?:series |film )?score",
    re.I)
# the noise an official theme wears in its name: « (…)» / « […]» groups and
# « - Theme» / « - Opening Theme» / « - Main Title»-style tails
_THEME_NOISE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_THEME_TAIL = re.compile(
    r"\s*[-–—]\s*(?:the\s+|official\s+)?(?:main\s+|opening\s+|title\s+)*"
    r"(?:theme|main\s+title)\b.*$", re.I)


def _itunes(params: dict) -> dict:
    """One iTunes Search call. No retries: it's a decoration asked beside
    the trailer, and a slow or dead iTunes must never hold a card hostage —
    the caller treats any exception as 'no theme' and doesn't cache it."""
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{_ITUNES_URL}?{q}",
                                 headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def _track_core(name: str) -> str:
    """A track name with its theme noise stripped: parenthetical/bracketed
    groups and « - Theme»-style tails. «Doctor Who (Opening Theme)» and
    «Doctor Who - Opening Theme» both come out as plain «Doctor Who»."""
    s = _THEME_NOISE.sub(" ", name or "")
    return _THEME_TAIL.sub("", s).strip()


def pick_theme_song(title: str, results: list, year=None) -> dict:
    """The one result of an iTunes search worth playing as the theme: the
    track's name IS the title once its theme noise is stripped (covers with
    the same name from nowhere still need the signal below to get in), the
    release carries a soundtrack signal in the track or the album, and it
    has a preview to play. Ranking (21-dic): an album whose normalized name
    STARTS with the title (the official score) beats a year match, which
    beats recency — the year PREFERS, never vetoes: official scores often
    arrive a beat after the show. Pure: the endpoint and the tests share it."""
    want = _norm(title)
    if not want:
        return {}
    y = str(year or "")[:4]
    cands = []
    for r in results or []:
        if not isinstance(r, dict) or not r.get("previewUrl"):
            continue
        if _norm(_track_core(r.get("trackName") or "")) != want:
            continue
        text = f"{r.get('collectionName') or ''} {r.get('trackName') or ''}"
        if not _THEME_SIGNAL.search(text):
            continue
        album_official = 1 if _norm(r.get("collectionName") or ""
                                   ).startswith(want) else 0
        ry = str(r.get("releaseDate") or "")[:4]
        year_match = 1 if (y.isdigit() and ry == y) else 0
        cands.append((album_official, year_match, ry, r))
    if not cands:
        return {}
    cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    r = cands[0][3]
    return {"url": r["previewUrl"],
            "title": r.get("trackName") or title,
            "artist": r.get("artistName") or ""}


def theme_song(db, title: str, year=None, kind: str = "") -> dict:
    """iTunes' 30-second preview of a title's theme song: {url, title,
    artist}, or {} when nothing trustworthy matches (movies almost never
    do — the hero then behaves as its base mode). Cached in KV, the NEGATIVE
    too, like the TMDB enrichment: a miss isn't re-probed on every visit,
    and an iTunes down doesn't poison the cache (the error is never stored).
    v2: the matching rule was relaxed (see pick_theme_song) — the old week-
    long negatives would otherwise keep saying "no" to titles the new rule
    now answers."""
    if not (title or "").strip():
        return {}
    kind = kind if kind in ("movie", "tv") else ""
    ck = f"itunes:song:v2:{kind}:{_norm(title)}:{str(year or '')[:4]}"
    hit = _cache_get(db, ck)
    if hit is not None:
        ttl = _THEME_TTL if hit.get("hit") else _THEME_MISS_TTL
        if _time.time() - (hit.get("ts") or 0) < ttl:
            return hit.get("hit") or {}
    try:
        d = _itunes({"term": title, "media": "music",
                     "entity": "musicTrack", "limit": 25})
    except Exception:
        return {}                    # iTunes down: don't cache the error
    out = pick_theme_song(title, d.get("results") or [], year)
    _cache_put(db, ck, {"hit": out or None, "ts": _time.time()})
    return out


# ── people (the cast faces open a card of their own) ────────────────────────

_PERSON_TTL = 3 * 86400          # a filmography doesn't change by the minute
_PERSON_SEARCH_TTL = 7 * 86400   # one search per actor per week, not per card


def person_details(db, tmdb_id: int, lang: str = "en") -> dict | None:
    """TMDB person card: photo, biography (in the user's language) and the
    filmography from combined_credits — the cast credits only, one entry per
    title even when the person has several credits in it, ordered
    chronologically: newest year first, the undated ones last, popularity as
    the tie-break inside a year (and still travelling as data). Cached 3 days
    per language. Marking each title against the libraries is the caller's
    job: this module doesn't know them. A TMDB 404 (no such person) raises
    HTTPError, like every other TMDB call."""
    if not tmdb_configured():
        return None
    lang = _lang_chain(lang)
    # person2: the filmography now travels chronological (year desc, undated
    # last) instead of by popularity — the old order isn't worth keeping warm
    ck = f"tmdb:person2:{tmdb_id}:{lang}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - _PERSON_TTL:
        return hit["data"]
    # the biography rides the user's language with English behind it: TMDB
    # answers the language it's asked and nothing else, and a minor actor
    # usually only has the English bio — the chain is the fallback
    q = f"{lang},en" if lang != "en" else "en"
    d = _tmdb(f"/person/{tmdb_id}", {}, q)
    cr = _tmdb(f"/person/{tmdb_id}/combined_credits", {}, q)
    films: dict[tuple, dict] = {}
    for c in cr.get("cast") or []:
        kind = {"movie": "movie", "tv": "tv"}.get(c.get("media_type") or "")
        tid = c.get("id")
        if not kind or not tid:
            continue
        title = c.get("title") or c.get("name") or ""
        year = (c.get("release_date") or c.get("first_air_date") or "")[:4] or None
        # TMDB glues several characters of one credit with « / »: keep the
        # first two («Hal Jordan / Hal» says it all, a dozen names don't)
        chars = [x.strip() for x in (c.get("character") or "").split("/") if x.strip()]
        f = films.get((kind, tid))
        if f is None:
            films[(kind, tid)] = {
                "kind": kind, "tmdb_id": tid, "title": title, "year": year,
                "role": " / ".join(chars[:2]),
                "poster": _img(c.get("poster_path"), "w342"),
                "popularity": c.get("popularity") or 0.0,
            }
        else:   # same title twice: never lose a poster or a role to a thinner credit
            f["poster"] = f["poster"] or _img(c.get("poster_path"), "w342")
            f["role"] = f["role"] or " / ".join(chars[:2])
    out = {
        "tmdb_id": tmdb_id,
        "name": d.get("name") or "",
        "also_known_as": d.get("also_known_as") or [],
        "birthday": d.get("birthday") or "",
        "birthplace": d.get("birthplace") or "",
        "deathday": d.get("deathday") or "",
        "bio": d.get("biography") or "",
        "profile": _img(d.get("profile_path"), "w500"),
        "imdb_id": d.get("imdb_id") or "",
        "filmography": sorted(
            films.values(),
            key=lambda f: (f["year"] is None,      # undated ride at the end
                           -(int(f["year"] or 0)),  # newest year first
                           -(f["popularity"] or 0.0))),  # inside a year: pop
    }
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def person_search(db, name: str) -> list:
    """TMDB /search/person trimmed and cached by normalized name: the cast
    fallback asks once per actor, not once per card. Names are language-
    neutral, so the search always rides English (known_for comes back in
    its original shape and the hint comparison is normalized too)."""
    q = _norm(name)
    if not q or not tmdb_configured():
        return []
    ck = f"tmdb:personsearch:{q}"
    hit = _cache_get(db, ck)
    if hit is not None and hit.get("fresh", 0) > _time.time() - _PERSON_SEARCH_TTL:
        return hit["data"]
    try:
        res = (_tmdb("/search/person", {"query": name.strip()}, "en")
               or {}).get("results") or []
    except Exception:
        return []               # TMDB down: no answer, and no door closed either
    out = [{"id": p.get("id"), "name": p.get("name") or "",
            "original_name": p.get("original_name") or "",
            "popularity": p.get("popularity") or 0.0,
            "known_for_department": p.get("known_for_department") or "",
            "known_for": [(k.get("title") or k.get("name") or "")
                          for k in (p.get("known_for") or [])]}
           for p in res[:20]]
    kv_put(db, ck, json.dumps({"fresh": _time.time(), "data": out}))
    return out


def person_resolve(db, name: str, hint: str = "") -> dict | None:
    """Who this cast name is, when TMDB says it without a shadow of a doubt.
    Only exact names count (normalized, original included). The hint — the
    title whose cast we're resolving — picks the candidate known for that
    title; without it a lone candidate wins alone and several need the top
    one to out-poll the runner-up five to one. Doubt answers None: a face
    that isn't clickable beats a face that opens the wrong actor."""
    q = _norm(name)
    if not q:
        return None
    exact = [c for c in person_search(db, name)
             if _norm(c["name"]) == q or _norm(c.get("original_name") or "") == q]
    if not exact:
        return None
    hn = _norm(hint) if hint else ""
    if hn:
        hits = [c for c in exact
                if any(_norm(t) == hn for t in c.get("known_for") or [])]
        if len({c["id"] for c in hits}) == 1:
            return hits[0]      # the one who was in this very title
        if hits:
            exact = hits        # several of them were: popularity decides below
    exact.sort(key=lambda c: -(c.get("popularity") or 0.0))
    if len(exact) == 1:
        return exact[0]
    top, second = exact[0], exact[1]
    if (top.get("popularity") or 0.0) >= 1.0 and \
            (top.get("popularity") or 0.0) >= 5 * max(second.get("popularity") or 0.0, 0.1):
        return top
    return None                 # homonyms too close to call: no link, no wrong door


def lookup(db, path: str, key: str = "", lang: str = "en",
           kind: str | None = None) -> dict:
    """{match: {...} | None} for the path; cached by path and language (the
    card in Spanish isn't valid if tomorrow you switch the interface to
    English). The negative is cached too: if TMDB falls again tomorrow, we
    don't hammer it. `key` qualifies the cache (src:4:peli.mkv) when the
    path alone is ambiguous. `kind` ('movie'|'tv') narrows the search when
    the catalog already says what it is."""
    if not (settings.current().get("tmdbApiKey") or ""):
        return {"match": None, "configured": False}
    lang = _lang_chain(lang)
    # v2: name cleaning admitted more junk (SDTV, M1080, pt1…); bumping the
    # version re-searches old negatives with the new parser
    # v3: the cast now travels with TMDB's photo — cards cached without
    # photos are re-searched lazily (one per visit, not all at once)
    ck = f"tmdb:v3:{lang}:{key or path}"
    # manual assignment («fix match» on the card): rules over any automatic
    # cache and over any language
    pin = db.get(KV, f"tmdb:pin:{key or path}")
    if pin:
        try:
            return json.loads(pin.value)
        except ValueError:
            pass
    r = db.get(KV, ck)
    if r:
        try:
            return json.loads(r.value)
        except ValueError:
            pass
    try:
        out = _lookup_fresh(parse_name(path), lang, kind)
    except Exception:
        return {"match": None}       # TMDB down: we don't cache the error
    out["parsed"] = parse_name(path)
    kv_put(db, ck, json.dumps(out))
    return out
