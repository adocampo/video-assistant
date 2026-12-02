"""Precalentado de metadatos: patearse la librería una vez y dejarlo todo en
la caché KV para que navegar no vuelva a tocar la red.

Sin precalentar, cada pantalla paga su viaje: el /all de Plex (el índice de
«¿la tengo?»), la ficha TMDB de cada serie, las temporadas… Con el
precalentado hecho, lo gordo vive en SQLite y la navegación es local. El
botón vive en Ajustes → Sistema → Coincidencia; las cachés siguen con sus
TTL de siempre, así que los datos no se enquistan: esto es un acelerador,
no una segunda fuente de verdad.

Corre en un hilo daemon con progreso en KV (lo lee la UI). Si el servidor
reinicia a media tanda, el estado se marca como interrumpido al consultarlo
— nada queda colgado.
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlmodel import Session, select

from . import metadata
from .db import KV, Library, engine, kv_put

KEY = "warmup:status"
# los dos idiomas de la UI: las fichas se cachean por idioma
LANGS = ("en", "es")

_thread = None
_lock = threading.Lock()


def _get(db) -> dict:
    r = db.get(KV, KEY)
    try:
        return json.loads(r.value) if r else {}
    except ValueError:
        return {}


def _set(db, **fields) -> None:
    st = _get(db)
    st.update(fields)
    kv_put(db, KEY, json.dumps(st))


def status(db) -> dict:
    """Estado para la UI. Un `running` de otro proceso (el servidor se
    reinició a media tanda) se reporta como interrumpido, no como eterno."""
    st = _get(db)
    if st.get("running") and st.get("pid") != os.getpid():
        return {**st, "running": False, "error": "interrupted"}
    return st


def start() -> str | None:
    """Lanza el precalentado; devuelve 'running' si ya había uno en marcha."""
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            return "running"
        _thread = threading.Thread(target=_run, daemon=True, name="vass-warmup")
        _thread.start()
        return None


def _run():
    try:
        with Session(engine) as db:
            _set(db, running=True, pid=os.getpid(), started=time.time(),
                 finished=None, phase="libraries", done=0, total=0,
                 current="", error=None)
        ids = _warm_libraries()
        _warm_tmdb(ids)
    except Exception as e:
        # el precalentado nunca se lleva el servidor por delante: lo que
        # pase, se anota y ya está
        try:
            with Session(engine) as db:
                _set(db, running=False, finished=time.time(),
                     error=str(e)[:300])
        except Exception:
            pass


def _warm_libraries() -> dict:
    """Reconstruye los índices «¿la tengo?» de todas las librerías (el /all
    de Plex, el índice de ficheros) y devuelve los tmdb_id encontrados."""
    from .routers.series import _inlibrary_added
    with Session(engine) as db:
        libs = db.exec(select(Library)).all()
        for i, lib in enumerate(libs):
            _set(db, phase="libraries", done=i, total=len(libs),
                 current=lib.title or "")
            for k in (f"inlib:plex:{lib.id}", f"inlib:fs:{lib.id}"):
                row = db.get(KV, k)
                if row:
                    db.delete(row)
            db.commit()
        # con las cachás fuera, el índice completo se reconstruye de verdad
        idx = _inlibrary_added(db, {}, True)
    out: dict = {"tv": [], "movie": []}
    for k in idx:
        kind, _, tid = k.partition(":")
        if tid.isdigit():
            out.setdefault(kind, []).append(int(tid))
    return out


def _warm_tmdb(ids: dict):
    """Fichas TMDB (total de temporadas, estado, sinopsis…) de todo lo que
    hay en librerías, en los dos idiomas de la UI. Paralelo: son cientos de
    llamadas y de otra forma sería de tebeo."""
    todo = [(kind, tid, lang)
            for kind in ("tv", "movie")
            for tid in ids.get(kind, [])
            for lang in LANGS]
    total = len(todo)
    with Session(engine) as db:
        _set(db, phase="tmdb", done=0, total=total)

    def one(kind, tid, lang):
        with Session(engine) as s:
            # force: el precalentado es también el refresco — si una serie se
            # canceló o ganó una temporada desde la última pasada, aquí se
            # actualiza la ficha cacheada (si no, la caché TMDB es para siempre)
            if kind == "tv":
                metadata.tv_details(s, tid, lang, force=True)
            else:
                metadata.movie_details(s, tid, lang, force=True)

    done = errs = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(one, *t) for t in todo]
        for f in as_completed(futs):
            done += 1
            try:
                f.result()
            except Exception:
                errs += 1
            if done % 5 == 0 or done == total:
                with Session(engine) as db:
                    _set(db, done=done, total=total)
    with Session(engine) as db:
        _set(db, running=False, finished=time.time(), current="",
             series=len(ids.get("tv", [])), movies=len(ids.get("movie", [])),
             errors=errs)
