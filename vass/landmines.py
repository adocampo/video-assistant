"""Learned landmines: player + container/codec combinations a device rejected
in direct play, and that it no longer trusts.

autoheal writes them when a direct play fails and the proxy remedy works;
resolution reads them (players.can_direct_play / playback._resolve_file) so
the next playback of that combination is born already normalized. There is no
per-movie setting: the device teaches, VASS remembers.

Signed by player KIND (techo5, ha, browser…), not per device: two TECHO5
Shows swallow the same thing. Signatures are `container` or
`container+videoCodec`; a container is only learned once two different codecs
inside it have failed (otherwise one HEVC movie in MKV would poison every MKV).
Persisted in KV: survives restarts, and can be cleared at will.
"""
import json
import logging
import threading

from .db import KV, engine

log = logging.getLogger("vass.landmines")
KEY = "landmines"

_lock = threading.Lock()
_cur: dict[str, list[str]] | None = None


def _load() -> dict[str, list[str]]:
    global _cur
    if _cur is None:
        from sqlmodel import Session
        try:
            with Session(engine) as db:
                r = db.get(KV, KEY)
                _cur = json.loads(r.value) if r else {}
        except Exception:      # noqa: BLE001 — no DB means no mines: nothing goes down
            _cur = {}
        if not isinstance(_cur, dict):
            _cur = {}
    return _cur


def hit(kind: str, container: str, vcodec: str = "") -> bool:
    """Has this combination already burned that device type before?"""
    if not container:
        return False
    with _lock:
        mines = _load().get(kind) or []
    sigs = {container}
    if vcodec:
        sigs.add(f"{container}+{vcodec}")
    return any(s in mines for s in sigs)


def learn(kind: str, container: str, vcodec: str = "") -> None:
    """Record a failure. The whole container is only burned after two
    different codecs have failed inside it."""
    if not kind or not container:
        return
    with _lock:
        mines = _load()
        got = set(mines.get(kind) or [])
        sig = f"{container}+{vcodec}" if vcodec else container
        if sig in got:
            return
        got.add(sig)
        if vcodec:
            same = [s for s in got if s.startswith(f"{container}+")
                    and s != sig]
            if same:
                got.add(container)
        mines[kind] = sorted(got)
        try:
            from sqlmodel import Session
            with Session(engine) as db:
                v = json.dumps(mines)
                r = db.get(KV, KEY)
                if r:
                    r.value = v
                else:
                    db.add(KV(key=KEY, value=v))
                db.commit()
        except Exception:      # noqa: BLE001 — in-memory is fine for this process
            log.warning("could not persist mine %s/%s", kind, sig)
        _cur = mines
    log.info("mine learned: %s ← %s", kind, sig)


def all_mines() -> dict[str, list[str]]:
    with _lock:
        return dict(_load())
