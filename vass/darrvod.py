"""Dispatcharr VOD: el catálogo del proveedor, disfrazado de librería Plex.

Dispatcharr se come el X-Tream del proveedor (pelis y series con episodios)
y lo sirve por REST con JWT; la reproducción pasa por su proxy propio
(/proxy/vod/{movie|episode}/{uuid}), que en LAN no pide credenciales
X-Tream: o JWT o lista blanca de redes, como el directo de canales.

Aquí traducimos ese catálogo a la forma Plex que ya digieren rejillas y
fichas — el mismo truco que fslib hizo con los ficheros sueltos. Las
librerías virtuales cuelgan de la fuente dispatcharr con source_key
"vod:movie" / "vod:tv".
"""
import asyncio
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

import httpx
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool

from .db import KV, Library, Source, engine
from . import config, dispatcharr, metadata

MOVIE_KEY = "vod:movie"
TV_KEY = "vod:tv"

# ffprobe habla ISO-639-2 y la SPA espera códigos cortos para lucirlos
_LANG2 = {"spa": "es", "eng": "en", "fre": "fr", "fra": "fr", "ger": "de",
          "deu": "de", "ita": "it", "por": "pt", "rus": "ru", "jpn": "ja",
          "cat": "ca", "glg": "gl", "eus": "eu"}


def ensure_libs(db: Session) -> None:
    """Una librería de pelis y una de series por fuente Dispatcharr."""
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
    # primera vez: arranque de la pasada TMDB de todo el catálogo (idempotente)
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
        raise ValueError("fuente dispatcharr no encontrada")
    return src


async def _vod_get(db: Session, src: Source, path: str,
                   params: dict | None = None):
    """GET contra la API de Dispatcharr, refrescando el JWT si caducó."""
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


# ── metadatos TMDB ─────────────────────────────────────────────────────────
# El catálogo X-Tream llega pelado o mentiroso: sin póster decente, sin
# sinopsis, géneros de relleno. TMDB pone la ficha digna; se cachea por uuid
# en KV (la copia no va a cambiar de peli) y una pasada en segundo plano
# rellena el catálogo entero para que las rejillas salgan guapas desde el
# primer día.

# v2: el reparto ahora incluye foto TMDB; las fichas viejas (sin fotos) se
# re-buscan perezosamente al visitar cada ítem
META = "darr:meta:v2:"


def meta_get(db: Session, uuid: str) -> dict | None:
    """Ficha TMDB guardada de una copia: None si no se ha buscado aún,
    {} si se buscó y no hubo match (negativo cacheado)."""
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
    """Ficha TMDB de una copia (movie|series), cacheada. Busca en un hilo:
    son varios HTTP por título y la pasada completa habla de miles."""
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
        # negativo solo si la búsqueda fue real (lookup añade "parsed" al
        # encontrar): si TMDB cayó o la clave es mala, no nos cerramos la puerta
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
    """Pega la ficha TMDB sobre el ítem con forma Plex: manda TMDB donde la
    tiene (póster, sinopsis, géneros) y el proveedor solo cubre huecos."""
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
        # y en la forma Plex (cast con thumb) para que la ficha luzca el
        # reparto igual que en las pelis de Plex
        d["cast"] = [{"name": c["name"], "role": c.get("role") or "",
                      "thumb": c.get("thumb") or ""} for c in m["cast"]]


async def ep_tmdb_map(db: Session, show_meta: dict | None, eps: list[dict],
                      lang: str) -> dict:
    """{(temporada, episodio): {title, overview, still}} desde TMDB, para
    bautizar episodios huérfanos. Una llamada por temporada, cacheada."""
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


_preheat = {"running": False}


def start_preheat(db: Session) -> None:
    """Pasada única en segundo plano: ficha TMDB para todo el catálogo VOD.
    Idempotente (marca en KV al terminar); lo llama /api/libraries. Ojo:
    ensure_libs corre en el hilo del route síncrono, sin loop: entonces se
    deja pendiente y items() (que sí es async) la arranca a la primera."""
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
                            except Exception:      # noqa: BLE001 — una mal no para la pasada
                                pass
                            await asyncio.sleep(0.05)   # TMDB agradece calma
                    if (page + 1) * size >= (r.get("total") or 0):
                        break
                    page += 1
            db.add(KV(key="darr:preheat:done",
                      value=datetime.now().isoformat()))
            db.commit()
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
        return None                       # 401, corte…: el llamante decide
    try:
        return json.loads(r.stdout or b"{}")
    except json.JSONDecodeError:
        return None


async def probe(db: Session, src: Source, ctype: str, uuid: str) -> dict | None:
    """Duración + pistas de audio/VS de una copia VOD, leídas con ffprobe a
    través del proxy (el índice del MKV vive al final: el Range hace el resto
    y son ~1 s). Cacheado en KV por uuid — la copia no cambia; si el proveedor
    la reemplaza, a aguantarse—. Con el JWT caducado, refrescar y una segunda
    intentona."""
    if not uuid:
        return None
    key = f"darrvod:probe3:{uuid}"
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
            # la primera pista de vídeo (las demás suelen ser portadas): la
            # resolución necesita saber si el aparato la decodifica
            video = {"codec": (s.get("codec_name") or "").lower(),
                     "width": s.get("width") or 0,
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
    """La sonda en forma Plex, que es como la ficha digesta las pistas."""
    return [{"duration": pr["duration_s"] * 1000,
             "bitrate": 0,
             "parts": [{"audio_streams": pr["audio"],
                        "subtitle_streams": pr["subs"]}]}]


_subs_jobs: dict[str, dict] = {}


def sub_key(cache_id: str, sindex: int) -> str:
    return f"{cache_id}:{sindex}"


def sub_cached(cache_id: str, sindex: int) -> Path | None:
    """ASS en caché, sin arrancar nada: el relay lo pregunta para decidir si
    puede quemar ya (si no, sirve sin VS y extrae de fondo)."""
    p = Path(config.CACHE_DIR) / f"darrvod-{cache_id}-{sindex}.ass"
    return p if p.exists() and p.stat().st_size else None


def _shift_time(t: str, back: int) -> str:
    """'H:MM:SS.cc' restándole `back` segundos (negativo = hacia atrás)."""
    h, m, rest = t.split(":", 2)
    s, _, cs = rest.partition(".")
    tot = max(0, int(h) * 3600 + int(m) * 60 + int(s) - back)
    return f"{tot // 3600}:{tot % 3600 // 60:02d}:{tot % 60:02d}.{cs or '00'}"


def shifted_ass(ass: Path, start: int) -> Path:
    """ASS con las marcas temporales corridas a -start. Con `-ss` antes del
    `-i` ffmpeg reinicia los PTS a cero, y libass pinta por PTS: sin desplazar
    el fichero, tras un seek los subtítulos salen desincronizados el salto.
    Son unos pocos KB: se reescribe por vuelo y se cachea por corte."""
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
    """Extrae la pista de subtítulo. Con pistas ASS la copia vuela; con SRT el
    muxer de .ass la rechaza en cabecera (solo admite codec ass), así que si
    el copy falla se reintenta convirtiendo a ASS: el rechazo de muxer es
    inmediato, no se pierde el demux. Lleva el progreso a `job` vía -progress:
    leer las VS exige demuxear la peli entera por la red del proveedor
    (varios minutos), y el usuario merece un %.
    Ojo: out_time_ms de ffmpeg viene en microsegundos, no en ms."""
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
    """Pista de subtítulo de una copia VOD en la caché: ASS tal cual para
    quemar a libass, y VTT convertido en local desde el ASS (una sola lectura
    remota, dos formatos). Cacheado por uuid+pista para siempre."""
    ass = Path(config.CACHE_DIR) / f"darrvod-{cache_id}-{sindex}.ass"
    if not (ass.exists() and ass.stat().st_size > 0):
        cfg = json.loads(src.config_json or "{}")
        rc = await run_in_threadpool(_ffmpeg_sub, url, cfg.get("token", ""),
                                     sindex, ass, job, dur_s)
        if rc != 0:
            try:   # JWT caducado a media extracción (caduca a los 30 min...)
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
            raise RuntimeError("ffmpeg no pudo extraer el subtítulo")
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
            raise RuntimeError("no se pudo convertir el subtítulo a VTT")
    return vtt


def start_extract(src_id: int, url: str, cache_id: str, sindex: int,
                  dur_s: int) -> str:
    """Extracción en segundo plano (la ficha la pide al elegir subtítulo):
    idempotente — si ya hay tarea en marcha o terminada, esa se devuelve."""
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
                # de paso el VTT para el navegador: conversión local del ASS,
                # instantánea, así el <track> también vuela cuando toca play
                await ensure_subs(db, src, url, cache_id, sindex, "vtt")
            job["state"], job["pct"] = "ready", 100
        except Exception:          # noqa: BLE001 — el estado lo cuenta arriba
            job["state"] = "error"

    asyncio.create_task(bg())
    return key


def sub_status(key: str) -> dict:
    j = _subs_jobs.get(key)
    if j:
        return j
    # VASS reiniciado: el estado en vivo se perdió, pero la caché manda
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
    """Página del catálogo con la forma del /items de Plex."""
    if _preheat.get("pending"):        # el arranque quedó pendiente (route sync)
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
    if _ctype(lib) == "movie":
        d = _movie_item(await _vod_get(db, src, f"/api/vod/movies/{rk}/"), src.id)
        pctype = "movie"
    else:
        # en la librería de series caen también los episodios (ratingKey
        # numérico = id de episodio): probar por él antes que por la serie,
        # que los ids son de tablas distintas y colisionan
        try:
            e = await _vod_get(db, src, f"/api/vod/episodes/{rk}/")
        except httpx.HTTPStatusError:
            e = None
        if e and e.get("series"):
            show = e["series"]
            d = _ep_item(e, src.id, show.get("name", ""), _logo(show))
            pctype = "episode"
        else:
            d = _series_item(await _vod_get(db, src, f"/api/vod/series/{rk}/"), src.id)
    d["library_id"] = lib.id
    d["media"] = []
    d["guids"] = []
    # duración y pistas reales, sondando el stream del proxy (cacheado): sin
    # esto las pelis X-Tream no tienen duración (el catálogo no la trae) y la
    # ficha no puede decir nada de audio/VS
    if pctype:
        try:
            pr = await probe(db, src, pctype, d["_darr"]["uuid"])
        except Exception:          # noqa: BLE001 — sonda fallida: ficha flaca pero viva
            pr = None
        if pr:
            d["media"] = _media_json(pr)
            if pr["duration_s"]:
                d["duration"] = pr["duration_s"] * 1000
    # ficha TMDB: póster, sinopsis, géneros y reparto los pone TMDB (el
    # catálogo del proveedor llega pelado o mentiroso); cacheado por uuid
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
    except Exception:              # noqa: BLE001 — TMDB caído: ficha pelada pero viva
        pass
    return d


_EP_PREFIX = re.compile(r"^.*?\bS\d{1,2}\s*E\d{1,3}\s*[-–]\s*", re.IGNORECASE)


async def resume_info(db: Session, lib: Library, rk: str) -> dict:
    """Lo justo para la fila «Seguir viendo» de una copia VOD: título, carátula
    y temporada/episodio a partir del id de catálogo que guarda la clave de
    visionado. Un solo HTTP al catálogo (hace falta el uuid para la ficha
    TMDB), y la ficha solo se lee de la caché: sin ffprobe ni TMDB en vivo,
    que la fila no se queda esperando."""
    src = _src_of(db, lib)
    if _ctype(lib) == "movie":
        d = _movie_item(await _vod_get(db, src, f"/api/vod/movies/{rk}/"), src.id)
        merge_meta(d, meta_get(db, d["_darr"]["uuid"]))
        return d
    try:
        e = await _vod_get(db, src, f"/api/vod/episodes/{rk}/")
    except httpx.HTTPStatusError:
        e = None
    if e and e.get("series"):
        show = e["series"]
        d = _ep_item(e, src.id, show.get("name", ""), _logo(show))
        m = meta_get(db, show.get("uuid") or "")
        if m and m.get("poster"):
            d["thumb"] = m["poster"]   # la del show, como hace la fila con Plex
        return d
    d = _series_item(await _vod_get(db, src, f"/api/vod/series/{rk}/"), src.id)
    merge_meta(d, meta_get(db, d["_darr"]["uuid"]))
    return d


def _ep_item(e: dict, src_id: int, show_title: str, poster: str) -> dict:
    name = e.get("name") or ""
    title = _EP_PREFIX.sub("", name)
    if title == name and show_title and name.startswith(show_title + " - "):
        title = name[len(show_title) + 3:]
    still = (e.get("custom_properties") or {}).get("movie_image") or poster
    return {
        "ratingKey": str(e["id"]), "kind": "episode", "type": "episode",
        "title": title or name, "summary": e.get("description") or "",
        "thumb": still,
        "parentIndex": e.get("season_number") or 1,
        "index": e.get("episode_number") or 0,
        "parentTitle": f"Temporada {e.get('season_number') or 1}",
        "grandparentRatingKey": str((e.get("series") or {}).get("id") or ""),
        "grandparentTitle": show_title,
        "duration": int((e.get("duration_secs") or 0)) * 1000,
        "originallyAvailableAt": e.get("air_date") or "",
        "addedAt": _epoch_ms(e.get("created_at")),
        "_darr": {"src": src_id, "uuid": e.get("uuid"), "ctype": "episode"},
    }


async def _episodes(db: Session, src: Source, sid: str) -> list[dict]:
    """Episodios de una serie. Dispatcharr los importa perezosamente: si el
    catálogo llegó sin ellos, provider-info se los arranca al proveedor."""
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
    """Temporadas de una serie, o los episodios de una temporada (rk "s|sid|n")."""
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
            "title": f"Temporada {n}", "parentIndex": n, "childCount": c,
            "parentRatingKey": rk, "thumb": poster,
        } for n, c in sorted(by_season.items())]
    for it in out:
        it["library_id"] = lib.id
    return out


async def leaves(db: Session, lib: Library, rk: str, lang: str) -> list[dict]:
    """Todos los episodios de la serie, de una pieza (vista «todos»)."""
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
