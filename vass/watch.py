"""Estado de visionado: qué se ha visto, qué a medias, y por dónde dejarlo.

Dos caminos alimentan el progreso:

- **Reproductor Web**: la SPA manda la posición exacta del <video> cada 15 s
  (POST /api/watch), también al pausar y al parar.
- **Aparatos tontos (Show, media_players genéricos)**: nadie pregunta al
  aparato dónde va — este trabajo acumula reloj mientras el sensor de estado
  dice "playing" (el mismo reloj que now_playing usa para la barra) y lo
  persiste cada 20 s, con el navegador cerrado.

Al llegar al final (o marcarlo a mano) el ítem queda "visto"; si se quedó a
medias, el punto de reanudación espera al siguiente intento, en el aparato
que sea: el estado es por usuario, no por reproductor.
"""
import asyncio
import json
import logging
import threading
import time

from sqlmodel import Session, select

from . import config, ha, players, plex
from .db import Library, PlaybackSession, Player, WatchState, engine, utcnow

log = logging.getLogger("vass.watch")

_INTERVAL = 20          # s entre estimaciones de los reproductores externos
_prog_last: dict[str, tuple[float, int]] = {}   # ítem → (mono, posición) último progreso a Plex
_END_SLACK = 90         # a menos de estos segundos del final → visto


def item_key_of(target: dict) -> str:
    """Señas estables del target para el visionado ('' si no aplica: TV en
    directo, que no se reanuda)."""
    k = target.get("kind")
    if k == "plex":
        return f"plex:{target.get('lib_id')}:{target.get('rating_key')}"
    if k == "darrvod":
        # el VOD de Dispatcharr cuelga de una librería virtual (es una Library
        # más): el visionado vive bajo plex:{lib}:{id}, la misma clave con la
        # que la ficha reanuda y marca visto — si el play escribiera otra, la
        # fila «Seguir viendo» nunca se enteraría de lo visto en VOD
        if target.get("lib_id") and target.get("rating_key"):
            return f"plex:{target['lib_id']}:{target['rating_key']}"
    if k == "file":
        return f"file:{target.get('src_id')}:{target.get('path')}"
    return ""


def kind_for(db: Session, item_key: str) -> str:
    """movie | episode según las señas (plex: el tipo de su librería;
    fichero suelto: película salvo mejor evidencia)."""
    parts = item_key.split(":")
    if parts[0] == "plex" and len(parts) > 1 and parts[1].isdigit():
        lib = db.get(Library, int(parts[1]))
        if lib and lib.kind == "show":
            return "episode"
    return "movie"


def _plex_conn_for(db: Session, lib_id: int) -> tuple[str, str]:
    lib = db.get(Library, lib_id)
    cfg = json.loads(lib.config_json or "{}") if lib else {}
    return cfg.get("base") or "", cfg.get("access_token") or ""


def _plex_sync(db: Session, item_key: str, watched: bool) -> None:
    """Lo visto POR AQUÍ se propaga a Plex (cuenta dueña de la librería: la
    que metió el pin, que por ahora somos todos). Fire-and-forget en un hilo:
    si Plex no está, el visionado de VASS sigue su vida sin enterarse."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_watched(base, tok, cid, parts[2], watched)
            log.info("plex: %s → %s", parts[2], "vista" if watched else "no vista")
        except Exception as e:      # noqa: BLE001
            log.debug("plex sync %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def _plex_sync_many(db: Session, item_keys: list[str], watched: bool) -> None:
    """Lo mismo pero en lote (marcar temporada/serie): un solo hilo que va
    episodio a episodio, no un hilo por episodio — marcar «Los Simpson» no
    puede soltar 774 hilos."""
    from .routers.plex import client_id
    cid = client_id()
    jobs = []
    for ik in item_keys:
        parts = ik.split(":", 2)
        if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
            continue
        base, tok = _plex_conn_for(db, int(parts[1]))
        if base and tok:
            jobs.append((base, tok, parts[2]))
    if not jobs:
        return

    def work():
        for base, tok, rk in jobs:
            try:
                plex.push_watched(base, tok, cid, rk, watched)
            except Exception as e:  # noqa: BLE001
                log.debug("plex bulk sync %s: %s", rk, e)

    threading.Thread(target=work, daemon=True).start()


def plex_progress(db: Session, item_key: str, position: int, duration: int) -> None:
    """Deja el punto «a medias» en Plex (/:/progress, state=paused): es lo que
    alimenta su «Seguir viendo», y de ahí lee VASS de vuelta si el progreso nació
    fuera (otro aparato reproduciendo directo en Plex). Estrangulado a un envío
    por minuto o cuando la posición avanza otro minuto: el corazón web llama
    cada 15 s y a Plex no le vamos a martillear así.
    TODO Jellyfin: POST /Sessions/Playing/Progress (ticks) y leer el respaldo
    de UserData.PlaybackPositionTicks."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    if position < 30 or not duration:
        return
    now = time.monotonic()
    last = _prog_last.get(item_key)
    if last and now - last[0] < 60 and abs(position - last[1]) < 60:
        return
    _prog_last[item_key] = (now, position)
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_progress(base, tok, cid, parts[2], position, duration)
        except Exception as e:      # noqa: BLE001
            log.debug("plex progress %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def plex_watchlist(db: Session, item_key: str, kind: str, add: bool) -> None:
    """Favorito VASS ↔ watchlist de Plex (la cuenta dueña de la librería).
    Solo series y pelis (los episodios no van al watchlist).
    TODO: con Jellyfin, el equivalente es su FavoriteItems (POST/DELETE
    /Users/{userId}/FavoriteItems/{itemId}) cuando haya fuente Jellyfin."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    if kind not in ("show", "movie"):
        return
    base, tok = _plex_conn_for(db, int(parts[1]))
    if not base or not tok:
        return
    from .routers.plex import client_id
    cid = client_id()

    def work():
        try:
            plex.push_watchlist(base, tok, cid, parts[2], add)
            log.info("plex watchlist: %s %s", parts[2], "añadida" if add else "quitada")
        except Exception as e:      # noqa: BLE001
            log.debug("plex watchlist %s: %s", item_key, e)

    threading.Thread(target=work, daemon=True).start()


def touch(db: Session, user_id: int, item_key: str, position: int,
          duration: int = 0, title: str = "", kind: str = "",
          completed: bool | None = None, sync: bool = True) -> None:
    """Apuntar progreso (o finalización) de un ítem. Auto-considera visto al
    acercarse al final, y deja de considerarlo si se vuelve al principio."""
    if not item_key:
        return
    row = db.get(WatchState, (user_id, item_key))
    if row is None:
        if not completed and position < 20:
            return                      # recién empezado: no merece fila
        row = WatchState(user_id=user_id, item_key=item_key,
                         kind=kind or kind_for(db, item_key))
    elif not completed and position <= 0:
        # un cero sobre fila existente (stop de una sesión Web sin estimación)
        # nunca pisa un punto guardado de verdad: eso lo hace el play desde cero
        return
    was = row.completed
    if title:
        row.title = title
    if kind:
        row.kind = kind
    if duration:
        row.duration_s = int(duration)
    if completed:
        row.completed = True
        if row.duration_s:
            row.position_s = row.duration_s
    else:
        row.position_s = max(0, int(position))
        d = row.duration_s
        if d and (row.position_s >= d - _END_SLACK
                  or row.position_s >= d * 0.92):
            row.completed = True
        elif d and row.position_s < d * 0.9:
            row.completed = False       # volvió al principio: de nuevo sin ver
    row.updated_at = utcnow()
    db.add(row)
    db.commit()
    # lo que cambió de "visto" aquí, cambia también allí fuera
    if sync:
        if row.completed and not was:
            _plex_sync(db, item_key, True)
        elif was and not row.completed:
            _plex_sync(db, item_key, False)
        if not row.completed:
            # el punto a-medias viaja siempre (por dentro lo estrangula plex_progress)
            plex_progress(db, item_key, row.position_s, row.duration_s)


def persist_session(db: Session, s: PlaybackSession, pos: int | None) -> None:
    """Volcar la posición de una sesión viva al estado de visionado (el
    trabajo de estimación y el stop() la usan)."""
    if not s.item_key or pos is None or pos < 0:
        return
    done = bool(s.duration_s and pos >= s.duration_s - _END_SLACK)
    touch(db, s.user_id, s.item_key, pos, s.duration_s, s.title,
          completed=done or None)


def mark_unwatched(db: Session, user_id: int, item_key: str,
                   kind: str = "", title: str = "", sync: bool = True) -> None:
    """Desmarcar a mano. Ojo: no borramos la fila, escribimos un "no vista"
    EXPRESO (a cero) — si no, en ítems de Plex el viewCount de Plex volvería a
    pintar el visto y el botón no se enteraría de que mandamos lo contrario."""
    if not item_key:
        return
    row = db.get(WatchState, (user_id, item_key))
    if row is None:
        row = WatchState(user_id=user_id, item_key=item_key,
                         kind=kind or kind_for(db, item_key))
    if title:
        row.title = title
    if kind:
        row.kind = kind
    row.completed = False
    row.position_s = 0
    row.updated_at = utcnow()
    db.add(row)
    db.commit()
    # el desmarque manual también viaja a Plex (si estaba visto por allí, fuera)
    if sync:
        _plex_sync(db, item_key, False)


def bulk_apply(db: Session, user_id: int, entries: list[dict],
               watched: bool) -> int:
    """Marcar visto/no visto en lote (temporada, serie, selección de la
    rejilla). entries: [{item_key, title, duration, kind}]. El aviso a Plex
    va en un único hilo secuencial, no uno por episodio."""
    keys = []
    for e in entries:
        ik = e.get("item_key") or ""
        if not ik:
            continue
        dur = int(e.get("duration") or 0)
        if watched:
            touch(db, user_id, ik, dur, dur, e.get("title") or "",
                  e.get("kind") or "", completed=True, sync=False)
        else:
            mark_unwatched(db, user_id, ik, e.get("kind") or "",
                           e.get("title") or "", sync=False)
        keys.append(ik)
    _plex_sync_many(db, keys, watched)
    return len(keys)


async def tick() -> None:
    """Una pasada: autoremplar los directos que el aparato rechazó, y avanzar
    y persistir la posición estimada de las sesiones externas vivas; cerrar
    las que el aparato ya dejó (swipe, final, apagón)."""
    from . import autoheal, playback
    if not (ha.ha_url() and ha.ha_token()):
        return
    with Session(engine) as db:
        any_live = db.exec(select(PlaybackSession.id).where(
            PlaybackSession.state == "playing")).first()
    if not any_live:
        return
    try:
        states = await ha.get_states(ha.ha_url(), ha.ha_token())
    except ha.HAError:
        return
    st = {e["entity_id"]: (e.get("state", ""), e.get("attributes") or {},
                           e.get("last_updated") or "")
          for e in states}
    # primero el remedio: si el aparato rebotó el directo, mejor relanzarlo
    # ya en este mismo latido que esperar al siguiente
    try:
        await autoheal.tick(st)
    except Exception:          # noqa: BLE001 — el remedio nunca debe tumbar el reloj
        log.exception("autoheal falló")
    with Session(engine) as db:
        live = db.exec(select(PlaybackSession).where(
            PlaybackSession.state == "playing",
            PlaybackSession.item_key != "")).all()
    if not live:
        return
    now = utcnow()
    with Session(engine) as db:
        for s in live:
            p = db.get(Player, s.player_id)
            if not p or p.kind == "browser":
                continue
            cfg = players.config_of(p)
            sensor = cfg.get("state_sensor") or cfg.get("media_player_entity")
            if not sensor:
                continue
            state, attrs = st.get(sensor, ("", {}, ""))[:2]
            if cfg.get("title_sensor"):
                title = st.get(cfg["title_sensor"], ("", {}, ""))[0] or s.title
            else:
                title = attrs.get("media_title") or s.title
            pos = playback._estimate_pos(p.id, state, title)
            if pos is not None and abs(pos - s.position_s) >= 5:
                s.position_s = pos
                db.add(s)
                persist_session(db, s, pos)
            elif (state in ("idle", "off", "unavailable", "unknown", "")
                    and (now - s.started_at).total_seconds() > 60):
                # el aparato lo paró él solito (o terminó): cierra la sesión y
                # si estaba al final, cuenta como visto
                s.state = "stopped"
                db.add(s)
                persist_session(db, s, s.position_s)
        db.commit()


_tasks: list[asyncio.Task] = []


async def start():
    _tasks.append(asyncio.create_task(_loop()))


async def stop():
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def _loop():
    await asyncio.sleep(12)     # con HA y las sesiones ya en pie
    while True:
        try:
            await tick()
        except Exception as e:      # noqa: BLE001 — un tick malo no mata el bucle
            log.debug("watch tick: %s", e)
        await asyncio.sleep(_INTERVAL)
