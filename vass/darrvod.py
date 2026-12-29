"""Dispatcharr VOD: the provider's catalog, disguised as a Plex library.

Dispatcharr swallows the provider's X-Tream (movies and series with episodes)
and serves it over REST with JWT; playback goes through its own proxy
(/proxy/vod/{movie|episode}/{uuid}), which on LAN doesn't ask for X-Tream
credentials: either JWT or a network whitelist, like live channels.

Here we translate that catalog into the Plex shape grids and cards already
digest — the same trick fslib did with loose files. The virtual libraries
hang off the dispatcharr source with source_key "vod:movie" / "vod:tv".
"""
import asyncio
import json
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

import httpx
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from .db import KV, Library, Source, engine, kv_put
from . import config, dispatcharr, metadata

MOVIE_KEY = "vod:movie"
TV_KEY = "vod:tv"

# the series library hands out two kinds of numeric ids and the tables
# collide (series 15 and episode 15 are both real, and different shows):
# a plain ratingKey is a SERIES — the grid's identity — and an episode
# rides with an `e|` prefix so a card never guesses which table to open.
_EP_REF = "e|"

# ffprobe speaks ISO-639-2 and the SPA expects short codes to display them
_LANG2 = {"spa": "es", "eng": "en", "fre": "fr", "fra": "fr", "ger": "de",
          "deu": "de", "ita": "it", "por": "pt", "rus": "ru", "jpn": "ja",
          "cat": "ca", "glg": "gl", "eus": "eu"}


def ensure_libs(db: Session) -> None:
    """One movies library and one series library per Dispatcharr source."""
    for src in db.exec(select(Source).where(Source.kind == "dispatcharr")).all():
        for key, kind, title in ((MOVIE_KEY, "movie", f"{src.name} Pelis"),
                                 (TV_KEY, "show", f"{src.name} Series")):
            exists = db.exec(select(Library).where(
                Library.source_id == src.id,
                Library.source_key == key)).first()
            if not exists:
                db.add(Library(source_id=src.id, source_key=key,
                               title=title, kind=kind, added=True,
                               config_json="{}"))
        db.commit()
    # first time: kick off the TMDB pass over the whole catalog (idempotent)
    start_preheat(db)


def is_darr(db: Session, lib: Library) -> bool:
    if not lib or not lib.source_id or not (lib.source_key or "").startswith("vod:"):
        return False
    src = db.get(Source, lib.source_id)
    return bool(src and src.kind == "dispatcharr")


def _ctype(lib: Library) -> str:
    return "movie" if lib.source_key == MOVIE_KEY else "series"


def _src_of(db: Session, lib: Library) -> Source:
    src = db.get(Source, lib.source_id)
    if not src:
        raise ValueError("dispatcharr source not found")
    return src


async def _vod_get(db: Session, src: Source, path: str,
                   params: dict | None = None):
    """GET against the Dispatcharr API, refreshing the JWT if it expired."""
    cfg = json.loads(src.config_json or "{}")

    async def go(tok):
        return await dispatcharr._get(cfg["url"], tok, path, params)

    try:
        return await go(cfg.get("token", ""))
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
    tok, cfg = await dispatcharr.refresh_token(cfg)
    src.config_json = json.dumps(cfg)
    db.commit()
    return await go(tok)


def _epoch_ms(iso: str | None) -> int:
    if not iso:
        return 0
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def _split_name(name: str) -> tuple[str, str]:
    """'Alien: Romulus (2024)' → ('Alien: Romulus', '2024')."""
    m = re.search(r"\s*\((\d{4})\)\s*$", name or "")
    if m:
        return name[:m.start()].strip(), m.group(1)
    return (name or "").strip(), ""


def _logo(item: dict) -> str:
    return ((item.get("logo") or {}).get("url")
            or (item.get("logo") or {}).get("cache_url") or "")


def _genres(s: str) -> list[str]:
    return [g.strip() for g in (s or "").split(",") if g.strip()]


# ── TMDB metadata ───────────────────────────────────────────────────────────
# The X-Tream catalog arrives bare or lying: no decent poster, no synopsis,
# filler genres. TMDB provides the dignified card; it's cached by uuid in KV
# (the copy isn't going to change movies) and a background pass fills the
# whole catalog so the grids look good from day one.

# v2: the cast now includes the TMDB photo; old cards (without photos) get
# lazily re-searched when visiting each item
META = "darr:meta:v2:"


def meta_get(db: Session, uuid: str) -> dict | None:
    """Stored TMDB card of a copy: None if not searched yet, {} if searched
    and there was no match (cached negative)."""
    if not uuid:
        return None
    r = db.get(KV, META + uuid)
    if not r:
        return None
    try:
        return json.loads(r.value)
    except ValueError:
        return None


async def enrich(db: Session, uuid: str, kind: str, title: str,
                 year, lang: str) -> dict | None:
    """TMDB card of a copy (movie|series), cached. Searches in a thread:
    it's several HTTP calls per title and the full pass speaks of thousands."""
    if not uuid or not (title or "").strip():
        return None
    hit = meta_get(db, uuid)
    if hit is not None:
        return hit or None
    if not metadata.tmdb_configured():
        return None
    path = f"{title} ({year})" if year else title
    r = await run_in_threadpool(
        metadata.lookup, db, path, f"darr:{uuid}", lang,
        "tv" if kind == "series" else "movie")
    m = r.get("match")
    if not m:
        # negative only if the search was real (lookup adds "parsed" when it
        # finds one): if TMDB fell or the key is bad, we don't close the door
        if "parsed" in r:
            db.add(KV(key=META + uuid, value="{}"))
            db.commit()
        return None
    out = {"tmdb_id": m["tmdb_id"], "title": m.get("title"),
           "year": m.get("year"), "genres": m.get("genres") or [],
           "overview": m.get("overview") or "", "rating": m.get("rating"),
           "cast": m.get("cast") or [], "poster": m.get("poster"),
           "backdrop": m.get("backdrop")}
    db.add(KV(key=META + uuid, value=json.dumps(out)))
    db.commit()
    return out


def merge_meta(d: dict, m: dict | None) -> None:
    """Pastes the TMDB card over the Plex-shaped item: TMDB wins where it has
    it (poster, synopsis, genres) and the provider only covers gaps."""
    if not m:
        return
    if m.get("poster"):
        d["thumb"] = m["poster"]
    if m.get("backdrop"):
        d["art"] = m["backdrop"]
    if m.get("overview"):
        d["summary"] = m["overview"]
    if m.get("genres"):
        d["genre"] = m["genres"]
    if m.get("year") and not d.get("year"):
        d["year"] = m["year"]
    if m.get("rating"):
        d["rating"] = m["rating"]
    if m.get("cast"):
        d["Roles"] = [{"tag": c["name"], "role": c.get("role") or ""}
                      for c in m["cast"]]
        # and in the Plex shape (cast with thumb) so the card shows the cast
        # just like Plex movies (the TMDB person id rides along: clickable faces)
        d["cast"] = [{"name": c["name"], "role": c.get("role") or "",
                      "thumb": c.get("thumb") or "",
                      "tmdb_person_id": c.get("tmdb_person_id")} for c in m["cast"]]


async def ep_tmdb_map(db: Session, show_meta: dict | None, eps: list[dict],
                      lang: str) -> dict:
    """{(season, episode): {title, overview, still}} from TMDB, to name
    orphan episodes. One call per season, cached."""
    if not show_meta or not show_meta.get("tmdb_id"):
        return {}
    out: dict = {}
    for sn in sorted({e.get("season_number") or 1 for e in eps}):
        s = await run_in_threadpool(metadata.tv_season, db,
                                    show_meta["tmdb_id"], sn, lang)
        if not s:
            continue
        for e in s.get("episodes") or []:
            out[(sn, e.get("episode"))] = e
    return out


def merge_ep(out: list[dict], emap: dict) -> None:
    for it in out:
        e = emap.get((it.get("parentIndex"), it.get("index")))
        if not e:
            continue
        if e.get("title"):
            it["title"] = e["title"]
        if e.get("overview"):
            it["summary"] = e["overview"]
        if e.get("still"):
            it["thumb"] = e["still"]


# ── «do I have it?» index of the VOD catalog ────────────────────────────────
# The person card marks its filmography against the libraries, and the VOD
# catalog is one of them. The TMDB cards live by uuid (darr:meta:v2), but the
# ficha needs the catalog id and the virtual library — so the index walks the
# catalog (id + uuid + the cached TMDB match) and lives in KV, rebuilt in the
# background once a day: reading it is a local read, never a trip to Plex.

INLIB = "darr:inlib:v1"
INLIB_TTL = 24 * 3600
_inlib = {"running": False}


def inlib_index(db: Session) -> dict | None:
    """{tmdb_id: {library_id, rating_key, title, year}} of the VOD copies
    whose TMDB match is known — None when cold or stale (the caller answers
    without the VOD marks and kick_inlib_build() heals the next visit);
    {} is a fresh answer that simply matched nothing."""
    r = db.get(KV, INLIB)
    if r:
        try:
            v = json.loads(r.value)
            if v.get("fresh", 0) > time.time() - INLIB_TTL:
                return v["data"]
        except ValueError:
            pass
    return None


def kick_inlib_build() -> None:
    """Rebuild the index in the background when it's missing or stale. Only
    from an async context (the catalog walk speaks httpx); a sync caller
    just leaves the marks off this round — the next async visit tries."""
    if _inlib["running"]:
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    _inlib["running"] = True
    asyncio.create_task(_build_inlib())


async def _build_inlib() -> None:
    try:
        out: dict = {}
        with Session(engine) as db:
            libs = [lib for lib in db.exec(select(Library)).all()
                    if is_darr(db, lib)]
            for lib in libs:
                src = _src_of(db, lib)
                movie = lib.source_key == MOVIE_KEY
                path = "/api/vod/movies/" if movie else "/api/vod/series/"
                page = 1
                while True:
                    try:
                        data = await _vod_get(db, src, path,
                                              {"page": page, "page_size": 200})
                    except Exception:      # noqa: BLE001 — half an index beats none
                        break
                    rows = data.get("results") or []
                    for r in rows:
                        m = meta_get(db, r.get("uuid") or "")
                        tid = (m or {}).get("tmdb_id")
                        if not tid:
                            continue
                        name, year = _split_name(r.get("name") or r.get("title") or "")
                        out[str(tid)] = {
                            "library_id": lib.id, "rating_key": str(r.get("id")),
                            "kind": "movie" if movie else "tv",
                            "title": name, "year": year or m.get("year") or "",
                        }
                    if not rows or page * 200 >= (data.get("count") or 0):
                        break
                    page += 1
            kv_put(db, INLIB, json.dumps({"fresh": time.time(), "data": out}))
    finally:
        _inlib["running"] = False


_preheat = {"running": False}


def start_preheat(db: Session) -> None:
    """Single background pass: TMDB card for the whole VOD catalog.
    Idempotent (KV mark when done); called by /api/libraries. Careful:
    ensure_libs runs in the sync route's thread, without a loop: so it's
    left pending and items() (which is async) starts it on the first call."""
    if _preheat["running"] or _preheat.get("pending"):
        return
    if db.get(KV, "darr:preheat:done"):
        return
    if not metadata.tmdb_configured():
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        _preheat["pending"] = True
        return
    _preheat["running"] = True
    asyncio.create_task(_preheat_bg())


async def _preheat_bg() -> None:
    try:
        with Session(engine) as db:
            for key, kind in ((MOVIE_KEY, "movie"), (TV_KEY, "series")):
                lib = db.exec(select(Library).where(
                    Library.source_key == key)).first()
                if not lib:
                    continue
                page, size = 0, 200
                while True:
                    r = await items(db, lib, page * size, size, "title",
                                    None, "es")
                    for it in r["items"]:
                        u = it["_darr"]["uuid"]
                        if not meta_get(db, u):
                            try:
                                await enrich(db, u, kind, it["title"],
                                             it.get("year") or "", "es")
                            except Exception:      # noqa: BLE001 — one bad one doesn't stop the pass
                                pass
                            await asyncio.sleep(0.05)   # TMDB appreciates calm
                    if (page + 1) * size >= (r.get("total") or 0):
                        break
                    page += 1
            db.add(KV(key="darr:preheat:done",
                      value=datetime.now().isoformat()))
            db.commit()
        # the catalog walk just filled the TMDB cards: the «do I have it?»
        # index of the VOD is now a cheap join over what the pass resolved
        await _build_inlib()
    finally:
        _preheat["running"] = False


def _ffprobe(url: str, tok: str) -> dict | None:
    cmd = ["ffprobe", "-v", "error",
           "-headers", f"Authorization: Bearer {tok}\r\n",
           "-print_format", "json", "-show_format", "-show_streams", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=45)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None                       # 401, cut…: the caller decides
    try:
        return json.loads(r.stdout or b"{}")
    except json.JSONDecodeError:
        return None


async def probe(db: Session, src: Source, ctype: str, uuid: str) -> dict | None:
    """Duration + audio/subtitle tracks of a VOD copy, read with ffprobe
    through the proxy (the MKV index lives at the end: Range does the rest
    and it's ~1 s). Cached in KV by uuid — the copy doesn't change; if the
    provider replaces it, tough luck—. With the JWT expired, refresh and one
    more attempt."""
    if not uuid:
        return None
    key = f"darrvod:probe4:{uuid}"
    hit = db.exec(select(KV).where(KV.key == key)).first()
    if hit:
        try:
            return json.loads(hit.value)
        except ValueError:
            pass
    cfg = json.loads(src.config_json or "{}")
    url = f"{cfg['url']}/proxy/vod/{ctype}/{uuid}"
    data = await run_in_threadpool(_ffprobe, url, cfg.get("token", ""))
    if data is None:
        try:
            tok, cfg = await dispatcharr.refresh_token(cfg)
        except httpx.HTTPError:
            return None
        src.config_json = json.dumps(cfg)
        db.commit()
        data = await run_in_threadpool(_ffprobe, url, tok)
    if not data:
        return None
    dur = int(float((data.get("format") or {}).get("duration") or 0))
    audio, subs, video = [], [], {}
    for s in data.get("streams", []):
        tags = s.get("tags") or {}
        d = {"index": s.get("index"),
             "codec": (s.get("codec_name") or "").lower(),
             "languageTag": _LANG2.get(tags.get("language"), tags.get("language") or ""),
             "default": bool((s.get("disposition") or {}).get("default")),
             "forced": bool((s.get("disposition") or {}).get("forced"))}
        if s.get("codec_type") == "video" and not video:
            # the first video track (the others are usually covers): the
            # resolution needs to know whether the device decodes it, and
            # the height feeds the player's quality cap (downscale only)
            video = {"codec": (s.get("codec_name") or "").lower(),
                     "width": s.get("width") or 0,
                     "height": s.get("height") or 0,
                     "pix_fmt": s.get("pix_fmt") or ""}
        if s.get("codec_type") == "audio":
            d["channels"] = s.get("channels") or 0
            d["selected"] = d["default"]
            audio.append(d)
        elif s.get("codec_type") == "subtitle":
            d["id"] = str(s.get("index"))
            subs.append(d)
    if not dur and not audio:
        return None
    out = {"duration_s": dur, "audio": audio, "subs": subs, "video": video}
    if hit:
        hit.value = json.dumps(out)
    else:
        db.add(KV(key=key, value=json.dumps(out)))
    db.commit()
    return out


def _media_json(pr: dict) -> list[dict]:
    """The probe in Plex shape, which is how the card digests tracks."""
    return [{"duration": pr["duration_s"] * 1000,
             "bitrate": 0,
             "parts": [{"audio_streams": pr["audio"],
                        "subtitle_streams": pr["subs"]}]}]


_subs_jobs: dict[str, dict] = {}


def sub_key(cache_id: str, sindex: int) -> str:
    return f"{cache_id}:{sindex}"


def sub_cached(cache_id: str, sindex: int) -> Path | None:
    """ASS in cache, without starting anything: the relay asks to decide
    whether it can burn already (if not, it serves without subs and extracts
    in the background)."""
    p = Path(config.CACHE_DIR) / f"darrvod-{cache_id}-{sindex}.ass"
    return p if p.exists() and p.stat().st_size else None


def _shift_time(t: str, back: int) -> str:
    """'H:MM:SS.cc' minus `back` seconds (negative = backwards)."""
    h, m, rest = t.split(":", 2)
    s, _, cs = rest.partition(".")
    tot = max(0, int(h) * 3600 + int(m) * 60 + int(s) - back)
    return f"{tot // 3600}:{tot % 3600 // 60:02d}:{tot % 60:02d}.{cs or '00'}"


def shifted_ass(ass: Path, start: int) -> Path:
    """ASS with the time marks shifted to -start. With `-ss` before the `-i`
    ffmpeg restarts the PTS at zero, and libass paints by PTS: without
    shifting the file, after a seek the subtitles come out desynchronized by
    the jump. It's a few KB: rewritten on the fly and cached per cut."""
    out = ass.with_name(f"{ass.stem}-{start}.shift.ass")
    if out.exists():
        return out
    lines = ass.read_text(errors="replace").splitlines()
    for i, ln in enumerate(lines):
        if not ln.startswith("Dialogue:"):
            continue
        f = ln.split(",", 9)
        if len(f) > 3:
            f[1], f[2] = _shift_time(f[1], start), _shift_time(f[2], start)
            lines[i] = ",".join(f)
    out.write_text("\n".join(lines))
    return out


def _ffmpeg_sub(url: str, tok: str, sindex: int, out: Path,
                job: dict | None = None, dur_s: int = 0) -> int:
    """Extracts the subtitle track. With ASS tracks the copy flies; with SRT
    the .ass muxer rejects it in the header (it only accepts the ass codec),
    so if the copy fails it retries converting to ASS: the muxer rejection
    is immediate, the demux isn't lost. It carries progress to `job` via
    -progress: reading the subs requires demuxing the whole movie over the
    provider's network (several minutes), and the user deserves a %.
    Careful: ffmpeg's out_time_ms comes in microseconds, not ms."""
    for codec in ("copy", "ass"):
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
               "-headers", f"Authorization: Bearer {tok}\r\n",
               "-i", url, "-map", f"0:s:{sindex}", "-c:s", codec,
               "-progress", "pipe:1", "-y", str(out)]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return 1
        for line in p.stdout or []:
            k, _, v = line.strip().partition("=")
            if k == "out_time_ms" and job is not None and dur_s:
                try:
                    job["pct"] = min(99, int(int(v) / 1e6) * 100 // dur_s)
                except ValueError:
                    pass
        try:
            rc = p.wait(timeout=900)
        except subprocess.TimeoutExpired:
            p.kill()
            return 1
        if rc == 0:
            return 0
    return 1


async def ensure_subs(db: Session, src: Source, url: str, cache_id: str,
                      sindex: int, fmt: str = "ass",
                      job: dict | None = None, dur_s: int = 0) -> Path:
    """A VOD copy's subtitle track in cache: ASS as-is for burning with
    libass, and VTT converted locally from the ASS (a single remote read,
    two formats). Cached by uuid+track forever."""
    ass = Path(config.CACHE_DIR) / f"darrvod-{cache_id}-{sindex}.ass"
    if not (ass.exists() and ass.stat().st_size > 0):
        cfg = json.loads(src.config_json or "{}")
        rc = await run_in_threadpool(_ffmpeg_sub, url, cfg.get("token", ""),
                                     sindex, ass, job, dur_s)
        if rc != 0:
            try:   # JWT expired mid-extraction (it expires at 30 min…)
                tok, cfg = await dispatcharr.refresh_token(cfg)
                src.config_json = json.dumps(cfg)
                db.commit()
            except httpx.HTTPError:
                tok = ""
            if tok:
                rc = await run_in_threadpool(_ffmpeg_sub, url, tok,
                                             sindex, ass, job, dur_s)
        if rc != 0 or not ass.exists() or not ass.stat().st_size:
            ass.unlink(missing_ok=True)
            raise RuntimeError("ffmpeg could not extract the subtitle")
    if fmt == "ass":
        return ass
    vtt = Path(config.CACHE_DIR) / f"darrvod-{cache_id}-{sindex}.vtt"
    if not (vtt.exists() and vtt.stat().st_size > 0):
        rc = await run_in_threadpool(lambda: subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error",
             "-i", str(ass), "-c:s", "webvtt", "-y", str(vtt)],
            capture_output=True, timeout=60).returncode)
        if rc != 0 or not vtt.exists() or not vtt.stat().st_size:
            vtt.unlink(missing_ok=True)
            raise RuntimeError("could not convert the subtitle to VTT")
    return vtt


def start_extract(src_id: int, url: str, cache_id: str, sindex: int,
                  dur_s: int) -> str:
    """Background extraction (the card asks for it when choosing a subtitle):
    idempotent — if a task is already running or done, that one is returned."""
    key = sub_key(cache_id, sindex)
    job = _subs_jobs.get(key)
    if job and job["state"] in ("running", "ready"):
        return key
    job = {"state": "running", "pct": 0}
    _subs_jobs[key] = job

    async def bg():
        try:
            with Session(engine) as db:
                src = db.get(Source, src_id)
                await ensure_subs(db, src, url, cache_id, sindex, "ass",
                                  job, dur_s)
                # the VTT too for the browser: local conversion of the ASS,
                # instant, so the <track> also flies when play comes
                await ensure_subs(db, src, url, cache_id, sindex, "vtt")
            job["state"], job["pct"] = "ready", 100
        except Exception:          # noqa: BLE001 — the state is reported above
            job["state"] = "error"

    asyncio.create_task(bg())
    return key


def sub_status(key: str) -> dict:
    j = _subs_jobs.get(key)
    if j:
        return j
    # VASS restarted: the live state was lost, but the cache rules
    cid, _, si = key.rpartition(":")
    try:
        if cid and sub_cached(cid, int(si)):
            return {"state": "ready", "pct": 100}
    except ValueError:
        pass
    return {"state": "error", "pct": 0}


def _movie_item(m: dict, src_id: int) -> dict:
    title, year = _split_name(m.get("name", ""))
    return {
        "ratingKey": str(m["id"]), "kind": "movie", "type": "movie",
        "title": title or m.get("name", ""), "year": year or str(m.get("year") or ""),
        "thumb": _logo(m), "summary": m.get("description") or "",
        "genre": _genres(m.get("genre")),
        "rating": m.get("rating") or "",
        "addedAt": _epoch_ms(m.get("created_at")),
        "duration": int((m.get("duration_secs") or 0)) * 1000,
        "viewCount": 0,
        "_darr": {"src": src_id, "uuid": m.get("uuid"), "ctype": "movie"},
    }


def _series_item(s: dict, src_id: int) -> dict:
    art = ((s.get("custom_properties") or {}).get("backdrop_path") or [""])
    return {
        "ratingKey": str(s["id"]), "kind": "show", "type": "show",
        "title": s.get("name") or "", "year": str(s.get("year") or ""),
        "thumb": _logo(s), "art": art[0] if art else "",
        "summary": s.get("description") or "",
        "genre": _genres(s.get("genre")),
        "rating": s.get("rating") or "",
        "addedAt": _epoch_ms(s.get("created_at")),
        "childCount": s.get("episode_count") or 0,
        "viewCount": 0,
        "_darr": {"src": src_id, "uuid": s.get("uuid"), "ctype": "series"},
    }


async def items(db: Session, lib: Library, start: int, size: int,
                sort: str, q: str | None, lang: str) -> dict:
    """Catalog page in the shape of Plex's /items."""
    if _preheat.get("pending"):        # the startup was left pending (sync route)
        _preheat["pending"] = False
        start_preheat(db)
    src = _src_of(db, lib)
    page = max(1, start // max(1, size) + 1)
    params: dict = {"page": page, "page_size": max(1, min(size, 200))}
    if q:
        params["search"] = q
    path = "/api/vod/movies/" if _ctype(lib) == "movie" else "/api/vod/series/"
    data = await _vod_get(db, src, path, params)
    rows = data.get("results", [])
    conv = _movie_item if _ctype(lib) == "movie" else _series_item
    out = [conv(r, src.id) for r in rows]
    for it in out:
        it["library_id"] = lib.id
        merge_meta(it, meta_get(db, it["_darr"]["uuid"]))
    return {"total": data.get("count", len(out)), "start": start, "items": out}


async def detail(db: Session, lib: Library, rk: str, lang: str) -> dict:
    src = _src_of(db, lib)
    pctype = ""
    show: dict = {}
    if _ctype(lib) == "movie":
        d = _movie_item(await _vod_get(db, src, f"/api/vod/movies/{rk}/"), src.id)
        pctype = "movie"
    elif rk.startswith(_EP_REF):
        # an episode ref is namespaced (see _EP_REF): the id belongs to the
        # episodes table, never guessed against the series one
        try:
            e = await _vod_get(db, src, f"/api/vod/episodes/{rk[len(_EP_REF):]}/")
        except httpx.HTTPStatusError:
            raise ValueError(f"episode {rk[len(_EP_REF):]} not found")
        show = e.get("series") or {}
        if not show:
            raise ValueError(f"episode {rk[len(_EP_REF):]} has no series")
        d = _ep_item(e, src.id, show.get("name", ""), _logo(show))
        pctype = "episode"
    else:
        # a plain numeric ratingKey is the series: the grid's identity. The
        # episode table used to be tried first and a colliding id dressed
        # the card of another show (Fariña wearing Absentia, owner 20-dic)
        try:
            s = await _vod_get(db, src, f"/api/vod/series/{rk}/")
        except httpx.HTTPStatusError:
            raise ValueError(f"series {rk} not found")
        d = _series_item(s, src.id)
        pctype = "series"
    d["library_id"] = lib.id
    d["media"] = []
    d["guids"] = []
    # real duration and tracks, probing the proxy's stream (cached): without
    # this the X-Tream movies have no duration (the catalog doesn't bring it)
    # and the card can't say anything about audio/subs. A series has no
    # stream of its own: only leaves get probed.
    if pctype in ("movie", "episode"):
        try:
            pr = await probe(db, src, pctype, d["_darr"]["uuid"])
        except Exception:          # noqa: BLE001 — failed probe: thin card but alive
            pr = None
        if pr:
            d["media"] = _media_json(pr)
            if pr["duration_s"]:
                d["duration"] = pr["duration_s"] * 1000
    # TMDB card: poster, synopsis, genres and cast come from TMDB (the
    # provider's catalog arrives bare or lying); cached by uuid
    m: dict | None = None
    try:
        if pctype == "episode":
            m = await enrich(db, show.get("uuid"), "series",
                             show.get("name", ""), show.get("year"), lang)
            merge_meta(d, m)
            merge_ep([d], await ep_tmdb_map(db, m, [{
                "season_number": d.get("parentIndex"),
                "episode_number": d.get("index")}], lang))
        else:
            m = await enrich(db, d["_darr"]["uuid"],
                             "movie" if pctype == "movie" else "series",
                             d["title"], d.get("year") or "", lang)
            merge_meta(d, m)
    except Exception:              # noqa: BLE001 — TMDB down: bare card but alive
        pass
    # the TMDB guid rides with the card: the web's furniture (rating chips,
    # related titles) speaks through it. An episode borrows its show's card
    # (the router's own fallback reads the episode's uuid, which knows nothing)
    if m and m.get("tmdb_id"):
        d["guids"] = [f"tmdb://{m['tmdb_id']}"]
    return d


_EP_PREFIX = re.compile(r"^.*?\bS\d{1,2}\s*E\d{1,3}\s*[-–]\s*", re.IGNORECASE)


async def resume_info(db: Session, lib: Library, rk: str) -> dict:
    """Just enough for the «Continue watching» row of a VOD copy: title,
    cover art and season/episode from the catalog id the watch key stores.
    One HTTP call to the catalog (the uuid is needed for the TMDB card;
    two for a legacy episode key, which only resolves after the series
    misses), and the card is only read from cache: no live ffprobe or TMDB,
    the row doesn't keep waiting."""
    src = _src_of(db, lib)
    if _ctype(lib) == "movie":
        d = _movie_item(await _vod_get(db, src, f"/api/vod/movies/{rk}/"), src.id)
        merge_meta(d, meta_get(db, d["_darr"]["uuid"]))
        return d
    if rk.startswith(_EP_REF):
        e = await _vod_get(db, src, f"/api/vod/episodes/{rk[len(_EP_REF):]}/")
        if e and e.get("series"):
            show = e["series"]
            d = _ep_item(e, src.id, show.get("name", ""), _logo(show))
            m = meta_get(db, show.get("uuid") or "")
            if m and m.get("poster"):
                d["thumb"] = m["poster"]   # the show's, like the row does with Plex
            return d
        raise ValueError(f"episode {rk[len(_EP_REF):]} not found")
    # a plain key is the series (the grid's identity). Before the episode
    # refs were namespaced a bare number could also be an episode: if the
    # series doesn't exist, the legacy episode gets its turn
    try:
        d = _series_item(await _vod_get(db, src, f"/api/vod/series/{rk}/"), src.id)
        merge_meta(d, meta_get(db, d["_darr"]["uuid"]))
        return d
    except httpx.HTTPStatusError:
        pass
    try:
        e = await _vod_get(db, src, f"/api/vod/episodes/{rk}/")
    except httpx.HTTPStatusError:
        e = None
    if e and e.get("series"):
        show = e["series"]
        d = _ep_item(e, src.id, show.get("name", ""), _logo(show))
        m = meta_get(db, show.get("uuid") or "")
        if m and m.get("poster"):
            d["thumb"] = m["poster"]
        return d
    raise ValueError(f"series {rk} not found")


def _ep_item(e: dict, src_id: int, show_title: str, poster: str) -> dict:
    name = e.get("name") or ""
    title = _EP_PREFIX.sub("", name)
    if title == name and show_title and name.startswith(show_title + " - "):
        title = name[len(show_title) + 3:]
    still = (e.get("custom_properties") or {}).get("movie_image") or poster
    return {
        "ratingKey": f"{_EP_REF}{e['id']}", "kind": "episode", "type": "episode",
        "title": title or name, "summary": e.get("description") or "",
        "thumb": still,
        "parentIndex": e.get("season_number") or 1,
        "index": e.get("episode_number") or 0,
        "parentTitle": f"Season {e.get('season_number') or 1}",
        "grandparentRatingKey": str((e.get("series") or {}).get("id") or ""),
        "grandparentTitle": show_title,
        "duration": int((e.get("duration_secs") or 0)) * 1000,
        "originallyAvailableAt": e.get("air_date") or "",
        "addedAt": _epoch_ms(e.get("created_at")),
        "_darr": {"src": src_id, "uuid": e.get("uuid"), "ctype": "episode"},
    }


async def _episodes(db: Session, src: Source, sid: str) -> list[dict]:
    """Episodes of a series. Dispatcharr imports them lazily: if the catalog
    arrived without them, provider-info pulls them from the provider."""
    eps = await _vod_get(db, src, f"/api/vod/series/{sid}/episodes/")
    if isinstance(eps, dict):
        eps = eps.get("results", [])
    if not eps:
        try:
            await _vod_get(db, src, f"/api/vod/series/{sid}/provider-info/",
                           {"force_refresh": "true"})
        except httpx.HTTPError:
            return []
        eps = await _vod_get(db, src, f"/api/vod/series/{sid}/episodes/")
        if isinstance(eps, dict):
            eps = eps.get("results", [])
    return eps


async def children(db: Session, lib: Library, rk: str, lang: str) -> list[dict]:
    """Seasons of a series, or the episodes of a season (rk "s|sid|n")."""
    src = _src_of(db, lib)
    if rk.startswith("s|"):
        _, sid, n = rk.split("|", 2)
        show = await _vod_get(db, src, f"/api/vod/series/{sid}/")
        poster = _logo(show)
        eps = await _episodes(db, src, sid)
        out = [_ep_item(e, src.id, show.get("name", ""), poster)
               for e in eps if (e.get("season_number") or 1) == int(n)]
        m = await enrich(db, show.get("uuid"), "series",
                         show.get("name", ""), show.get("year"), lang)
        merge_ep(out, await ep_tmdb_map(db, m, eps, lang))
    else:
        show = await _vod_get(db, src, f"/api/vod/series/{rk}/")
        poster = _logo(show)
        by_season: dict[int, int] = {}
        for e in await _episodes(db, src, rk):
            by_season[e.get("season_number") or 1] = \
                by_season.get(e.get("season_number") or 1, 0) + 1
        out = [{
            "ratingKey": f"s|{rk}|{n}", "kind": "season", "type": "season",
            "title": f"Season {n}", "parentIndex": n, "childCount": c,
            "parentRatingKey": rk, "thumb": poster,
        } for n, c in sorted(by_season.items())]
    for it in out:
        it["library_id"] = lib.id
    return out


async def leaves(db: Session, lib: Library, rk: str, lang: str) -> list[dict]:
    """All the series' episodes, in one piece («all» view)."""
    src = _src_of(db, lib)
    if rk.startswith("s|"):
        return await children(db, lib, rk, lang)
    show = await _vod_get(db, src, f"/api/vod/series/{rk}/")
    poster = _logo(show)
    eps = sorted(await _episodes(db, src, rk),
                 key=lambda e: (e.get("season_number") or 1,
                                e.get("episode_number") or 0))
    out = [_ep_item(e, src.id, show.get("name", ""), poster) for e in eps]
    m = await enrich(db, show.get("uuid"), "series",
                     show.get("name", ""), show.get("year"), lang)
    merge_ep(out, await ep_tmdb_map(db, m, eps, lang))
    for it in out:
        it["library_id"] = lib.id
    return out
