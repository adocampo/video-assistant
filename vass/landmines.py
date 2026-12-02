"""Minas aprendidas: combinaciones de reproductor + contenedor/códec que un
aparato rechazó en directo y de las que ya no vuelve a fiarse.

Las escribe autoheal cuando un directo falla y el remedio por proxy funciona;
las lee la resolución (players.can_direct_play / playback._resolve_file) para
que la próxima reproducción de esa combinación nazca ya normalizada. No hay
ajuste por película: el aparato enseña, VASS recuerda.

Se firma por KIND de reproductor (techo5, ha, browser…), no por aparato: dos
Shows TECHO5 tragan lo mismo. Las firmas son `contenedor` o
`contenedor+códecVídeo`; un contenedor solo se aprende cuando han fallado dos
códecs distintos dentro de él (si no, una peli HEVC en MKV envenenaría todos
los MKV). Persiste en KV: sobrevive a reinicios, se puede borrar sin más.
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
        except Exception:      # noqa: BLE001 — sin BD no hay minas: no tumba nada
            _cur = {}
        if not isinstance(_cur, dict):
            _cur = {}
    return _cur


def hit(kind: str, container: str, vcodec: str = "") -> bool:
    """¿Esta combinación ya quemó a ese tipo de aparato antes?"""
    if not container:
        return False
    with _lock:
        mines = _load().get(kind) or []
    sigs = {container}
    if vcodec:
        sigs.add(f"{container}+{vcodec}")
    return any(s in mines for s in sigs)


def learn(kind: str, container: str, vcodec: str = "") -> None:
    """Anotar un fallo. El contenedor entero solo se quema tras dos códecs
    distintos fallidos dentro de él."""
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
        except Exception:      # noqa: BLE001 — en memoria vale para el proceso
            log.warning("no se pudo persistir la mina %s/%s", kind, sig)
        _cur = mines
    log.info("mina aprendida: %s ← %s", kind, sig)


def all_mines() -> dict[str, list[str]]:
    with _lock:
        return dict(_load())
