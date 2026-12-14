"""Teleonline's national grid: the XMLTV feed as the generic EPG.

RTVE only publishes the evening window of its own channels and nothing for
the fast ones, so plugin channels arrive with hollow or truncated guides.
The teleonline feed (https://teleonline.github.io/epg/epg.xml.gz, GitHub
Pages, updated daily) covers 660+ Spanish channels with episode-level
synopses, which is exactly what the unified guide card and «Next airings»
need for plugin channels.

The feed is ~5 MB gzipped (~45 MB of XML), so it's parsed with iterparse
and only the mapped channels inside `now−24h … now+7d` are stored. A failed
download keeps the previous data (stale-while-error) and retries next cycle.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import logging
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import httpx
from sqlalchemy import Index
from sqlmodel import Field, Session, SQLModel, col, delete, select

from .db import KV, engine, kv_put

log = logging.getLogger("vass.teleonline")

FEED_URL = "https://teleonline.github.io/epg/epg.xml.gz"

_REFRESH_S = 12 * 3600        # the feed updates daily: twice a day is plenty
_FAIL_RETRY_S = 600           # a failed download retries soon, not in 12 h
_BACK_S = 86400               # keep yesterday: cards opened near midnight
_FWD_S = 7 * 86400            # a week ahead: the card's «Next airings»
_LAST_KEY = "tele:last"       # KV: epoch of the last successful store

# our channel name (plugin va-tve / Dispatcharr) → teleonline's channel id.
# Spanish literals: data, not prose. Aliases that don't collapse under
# normalize() (endonyms, «24h») get their own line.
CHANNEL_MAP = {
    "La 1": "La 1 HD",
    "La 2": "La 2",
    "La 2 Catalunya": "La 2 Cataluña",
    "La 2 Cataluña": "La 2 Cataluña",
    "Clan": "Clan",
    "24 Horas": "24 Horas",
    "24h": "24 Horas",
    "Teledeporte": "Teledeporte",
    "La Promesa": "La Promesa",
    "Cocina": "Cocina",
    "Cuéntame": "Cuéntame",
    "Al cielo con ella": "Al cielo con ella",
    "La Revuelta": "La Revuelta",
    "Somos Cine": "Somos Cine",
    "Conciertos": "Los Conciertos de Radio 3",
    "Los Conciertos de Radio 3": "Los Conciertos de Radio 3",
    "Antena 3": "Antena 3 HD",
    "La Sexta": "La Sexta HD",
    "Telecinco": "Telecinco HD",
    "Cuatro": "Cuatro HD",
}


def normalize(name: str) -> str:
    """lowercase without accents or extra spaces, and without the «RTVE Play»
    the plugin prefixes (or suffixes) its fast-channel names with: for
    matching our channel names against the map."""
    s = unicodedata.normalize("NFKD", str(name or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"^rtve play\s+|\s+rtve play$", "", s.strip())
    return " ".join(s.split())


# normalized our-name → teleonline id, and normalized teleonline id → same id
_BY_NORM = {normalize(k): v for k, v in CHANNEL_MAP.items()}
_TELE_IDS = {normalize(v): v for v in CHANNEL_MAP.values()}

# unmapped names already logged since the last refresh (once per refresh,
# not once per request)
_unmapped_logged: set[str] = set()


def tele_id(channel_name: str) -> str | None:
    """teleonline's channel id for one of our channel names; None when the
    channel has no mapping (the card then keeps the source's own guide)."""
    tid = _BY_NORM.get(normalize(channel_name))
    if tid is None:
        key = normalize(channel_name)
        if key and key not in _unmapped_logged:
            _unmapped_logged.add(key)
            log.info("teleonline: no mapping for channel %r", channel_name)
    return tid


class TeleProgramme(SQLModel, table=True):
    """One airing from the teleonline feed. `channel` stores teleonline's own
    channel id («La 1 HD»); year and rating are text because that's how the
    feed writes them («2021», «6.2»)."""
    __tablename__ = "tele_programme"
    __table_args__ = (Index("ix_tele_programme_channel_start",
                            "channel", "start"),)

    id: int | None = Field(default=None, primary_key=True)
    channel: str = ""
    start: float          # epoch
    stop: float           # epoch
    title: str = ""
    synopsis: str = ""
    category: str = ""
    year: str = ""
    rating: str = ""
    icon: str = ""


# --- feed parsing ---------------------------------------------------------

# the desc carries structure, not prose:
#   «Género1,Género2 | 2021 | TP | *6.2/10\n· synopsis\n· País: España»
# unrecognized pieces stay in the synopsis, never dropped. Spanish literals:
# data, not prose.
_YEAR = re.compile(r"^\d{4}$")
_RATING = re.compile(r"^\*?(\d+(?:[.,]\d+)?)\s*/\s*10$")
_AGE_TOKENS = {"tp", "ap", "x"}
_AGE_NUM = re.compile(r"^\+?\d{1,2}$")     # «TP», «+12», «16»…
# bullets that are credits, not the synopsis itself
_CREDIT = re.compile(r"^(?:Pa[ií]s|Direcci[oó]n|Guion|Guionista|Reparto"
                     r"|Interpretaci[oó]n|Interpreta|Productora|Producci[oó]n"
                     r"|Presenta|M[uú]sica|Clasificaci[oó]n|T[ií]tulo):?\s+",
                     re.I)


def parse_desc(desc: str) -> dict:
    """{category, year, rating, synopsis} of the feed's structured desc.
    Defensive: a missing year, rating or even the whole header never loses
    text — whatever can't be parsed rides in the synopsis, and a synopsis
    that parses to nothing keeps the raw desc."""
    desc = (desc or "").strip()
    out = {"category": "", "year": "", "rating": "", "synopsis": desc}
    if not desc:
        out["synopsis"] = ""
        return out
    lines = desc.split("\n")
    head, body = lines[0], lines[1:]
    if "|" in head:
        leftovers = []
        for i, part in enumerate(p.strip() for p in head.split("|")):
            m = _RATING.match(part)
            if m and not out["rating"]:
                out["rating"] = m.group(1).replace(",", ".")
            elif _YEAR.match(part) and not out["year"]:
                out["year"] = part
            elif part.lower() in _AGE_TOKENS or _AGE_NUM.match(part):
                pass                      # age rating: the card doesn't show it
            elif i == 0 and not out["category"]:
                out["category"] = part    # the genres come first
            else:
                leftovers.append(part)
        if leftovers:                     # a header we didn't understand
            body = [" | ".join(leftovers)] + body
    else:
        body = lines                      # no header: the whole desc is prose
    syn = []
    for ln in body:
        ln = ln.strip().lstrip("·").strip()
        if not ln or _CREDIT.match(ln):
            continue
        syn.append(ln)
    if syn:
        out["synopsis"] = " ".join(syn)
    return out


def _ts(s: str) -> float:
    """XMLTV time («20261213203000 +0100») to epoch; 0.0 when it isn't one."""
    s = (s or "").strip()
    for fmt in ("%Y%m%d%H%M%S %z", "%Y%m%d%H%M%S"):
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return 0.0


def _programme(elem) -> dict | None:
    """One <programme> element as row fields; None when unusable (no channel,
    no title or broken times)."""
    start, stop = _ts(elem.get("start")), _ts(elem.get("stop"))
    title = (elem.findtext("title") or "").strip()
    if not (elem.get("channel") or "").strip() or not title \
            or not start or stop <= start:
        return None
    d = parse_desc(elem.findtext("desc") or "")
    if not d["category"]:                 # the <category> tag backs up the desc
        d["category"] = (elem.findtext("category") or "").strip()
    icon = elem.find("icon")
    return {"channel": elem.get("channel").strip(), "start": start,
            "stop": stop, "title": title, "synopsis": d["synopsis"],
            "category": d["category"], "year": d["year"],
            "rating": d["rating"],
            "icon": icon.get("src", "") if icon is not None else ""}


def _iter_programmes(data: bytes):
    """Yield the feed's programmes one by one: 45 MB of XML never live in
    memory at once (each element is cleared as soon as it's read)."""
    root = None
    n = 0
    for event, elem in ET.iterparse(io.BytesIO(data),
                                    events=("start", "end")):
        if event == "start":
            if root is None:
                root = elem               # the <tv> element
            continue
        if elem.tag != "programme":
            continue
        prog = _programme(elem)
        elem.clear()
        n += 1
        if n % 5000 == 0 and root is not None:
            root.clear()                  # cleared children still hang off it
        if prog:
            yield prog


def store(xml_bytes: bytes) -> int:
    """Parse the feed and replace the table with the mapped channels inside
    the window (the purge of aired stuff is inherent: only the window is
    stored). Runs in a worker thread; a parse error leaves the old data
    untouched. Returns the rows stored."""
    now = time.time()
    lo, hi = now - _BACK_S, now + _FWD_S
    rows: list[TeleProgramme] = []
    channels: set[str] = set()
    for prog in _iter_programmes(xml_bytes):
        tid = _TELE_IDS.get(normalize(prog["channel"]))
        if tid is None or prog["stop"] <= lo or prog["start"] >= hi:
            continue
        prog["channel"] = tid
        rows.append(TeleProgramme(**prog))
        channels.add(tid)
    with Session(engine) as db:
        db.exec(delete(TeleProgramme))
        db.add_all(rows)
        kv_put(db, _LAST_KEY, str(now))
        db.commit()
    _unmapped_logged.clear()
    log.info("teleonline: %d programmes stored (%d channels)",
             len(rows), len(channels))
    return len(rows)


async def _download() -> bytes:
    async with httpx.AsyncClient(
            timeout=httpx.Timeout(120.0, connect=15.0),
            follow_redirects=True) as c:
        r = await c.get(FEED_URL)
        r.raise_for_status()
        return gzip.decompress(r.content)


_lock = asyncio.Lock()


async def refresh() -> int | None:
    """Download and store the feed; None on any failure, with the previous
    data kept (stale-while-error). The lock keeps the loop and the manual
    button from doubling the work."""
    from starlette.concurrency import run_in_threadpool
    async with _lock:
        try:
            data = await _download()
            return await run_in_threadpool(store, data)
        except Exception as e:        # noqa: BLE001
            log.warning("teleonline refresh failed (keeping previous data): %s", e)
            return None


def last_refresh(db: Session) -> float | None:
    """Epoch of the last successful store (None if there never was one)."""
    r = db.get(KV, _LAST_KEY)
    return float(r.value) if r else None


# --- lookups ---------------------------------------------------------------

def slim(r: TeleProgramme) -> dict:
    """Program shape the card consumes (start/end ISO, like epg.slim)."""
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return {"title": r.title, "description": r.synopsis,
            "start": iso(r.start), "end": iso(r.stop),
            "year": r.year, "rating": r.rating,
            "genres": [g.strip() for g in (r.category or "").split(",")
                       if g.strip()],
            "icon": r.icon}


def now_next(db: Session, channel_name: str,
             ts: float | None = None) -> dict | None:
    """{now, next} of one of our channels according to the national grid;
    None when the channel has no mapping or no data (the card then behaves
    exactly as before). `ts` (epoch) defaults to now: the card passes the
    start of the program it was opened with."""
    tid = tele_id(channel_name)
    if tid is None:
        return None
    t = ts or time.time()
    a = db.exec(select(TeleProgramme).where(
        TeleProgramme.channel == tid, TeleProgramme.start <= t,
        TeleProgramme.stop > t)
        .order_by(col(TeleProgramme.start).desc())).first()
    nxt = db.exec(select(TeleProgramme).where(
        TeleProgramme.channel == tid, TeleProgramme.start > t)
        .order_by(TeleProgramme.start)).first()
    if a is None and nxt is None:
        return None
    return {"now": slim(a) if a else None, "next": slim(nxt) if nxt else None}


def upcoming(db: Session, title: str, days: int = 7,
             limit: int = 24) -> list[dict]:
    """Future slots of a title across every mapped channel (the plugin card's
    «Next airings»): normalized-title match, so the same strip spelled
    differently by another channel still counts. Empty list when nothing is
    coming: never an error."""
    from . import metadata
    from .epg import _UP_WORDS
    want = metadata._norm(title)
    if not want:
        return []
    days = max(1, min(int(days or 7), 30))
    now = time.time()
    # cheap SQL prefilter (the real test is the _norm equality below). The
    # runs are plain ASCII on purpose: SQLite's lower() doesn't fold accents,
    # so a pattern carrying an «Í» would never match «EL ESPÍA»
    runs = _UP_WORDS.findall((title or "").lower())
    if not runs:
        runs = re.findall(r"[a-z0-9]{2,}", (title or "").lower())
    like = f"%{max(runs, key=len)}%" if runs else f"%{(title or '').strip()}%"
    rows = db.exec(select(TeleProgramme).where(
        TeleProgramme.start > now,
        TeleProgramme.start < now + days * 86400,
        col(TeleProgramme.title).ilike(like)).order_by(TeleProgramme.start)
        ).all()
    out, seen = [], set()
    for r in rows:
        if metadata._norm(r.title) != want:
            continue
        dk = (r.channel, r.start)
        if dk in seen:
            continue
        seen.add(dk)
        out.append(slim(r) | {"channel": r.channel, "name": r.channel})
    return out[:max(1, limit)]


# --- refresh scheduling ------------------------------------------------------

_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _loop():
    from .settings import current as cur_settings
    await asyncio.sleep(10)           # let the server start up: the 45 MB
    while True:                       # download must never block the UI
        delay = _REFRESH_S
        if cur_settings().get("teleEpgEnabled", True):
            if await refresh() is None:
                delay = _FAIL_RETRY_S
        else:
            delay = 300               # toggle off: poll it, don't download
        await asyncio.sleep(delay)
