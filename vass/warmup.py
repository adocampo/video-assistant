"""Metadata preheating: walk the library once and leave everything in the KV
cache so browsing never touches the network again.

Without preheating, every screen pays for its trip: Plex's /all (the «do I
have it?» index), the TMDB card of each series, the seasons… With the
preheating done, the heavy stuff lives in SQLite and browsing is local. The
button lives in Settings → System → Matching; the caches keep their usual
TTLs, so data doesn't go stale: this is an accelerator, not a second source
of truth.

Runs in a daemon thread with progress in KV (the UI reads it). If the server
restarts mid-run, the state is reported as interrupted when queried — nothing
is left hanging.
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
# the two UI languages: cards are cached per language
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
    """State for the UI. A `running` from another process (the server
    restarted mid-run) is reported as interrupted, not as eternal."""
    st = _get(db)
    if st.get("running") and st.get("pid") != os.getpid():
        return {**st, "running": False, "error": "interrupted"}
    return st


def start() -> str | None:
    """Launches the preheating; returns 'running' if one was already in flight."""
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
        # preheating never takes the server down with it: whatever happens,
        # it gets noted and that's it
        try:
            with Session(engine) as db:
                _set(db, running=False, finished=time.time(),
                     error=str(e)[:300])
        except Exception:
            pass


def _warm_libraries() -> dict:
    """Rebuilds the «do I have it?» indexes of all libraries (Plex's /all,
    the file index) and returns the tmdb_ids found."""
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
        # with the caches out, the full index really gets rebuilt
        idx = _inlibrary_added(db, {}, True)
    out: dict = {"tv": [], "movie": []}
    for k in idx:
        kind, _, tid = k.partition(":")
        if tid.isdigit():
            out.setdefault(kind, []).append(int(tid))
    return out


def _warm_tmdb(ids: dict):
    """TMDB cards (season total, status, synopsis…) of everything in the
    libraries, in the two UI languages. Parallel: it's hundreds of calls and
    any other way it would take forever."""
    todo = [(kind, tid, lang)
            for kind in ("tv", "movie")
            for tid in ids.get(kind, [])
            for lang in LANGS]
    total = len(todo)
    with Session(engine) as db:
        _set(db, phase="tmdb", done=0, total=total)

    def one(kind, tid, lang):
        with Session(engine) as s:
            # force: preheating is also the refresh — if a series got canceled
            # or gained a season since the last pass, the cached card gets
            # updated here (otherwise the TMDB cache is forever)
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
