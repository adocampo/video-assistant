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

from sqlmodel import Session, select

from . import config, ha, players, plex
from .db import Library, PlaybackSession, Player, WatchState, engine, utcnow

log = logging.getLogger("va.watch")

_INTERVAL = 20          # s entre estimaciones de los reproductores externos
_END_SLACK = 90         # a menos de estos segundos del final → visto


def item_key_of(target: dict) -> str:
    """Señas estables del target para el visionado ('' si no aplica: TV en
    directo, que no se reanuda)."""
    k = target.get("kind")
    if k == "plex":
        return f"plex:{target.get('lib_id')}:{target.get('rating_key')}"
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


def _plex_sync(db: Session, item_key: str, watched: bool) -> None:
    """Lo visto POR AQUÍ se propaga a Plex (cuenta dueña de la librería: la
    que metió el pin, que por ahora somos todos). Fire-and-forget en un hilo:
    si Plex no está, el visionado de VA sigue su vida sin enterarse."""
    parts = item_key.split(":", 2)
    if len(parts) != 3 or parts[0] != "plex" or not parts[1].isdigit():
        return
    lib = db.get(Library, int(parts[1]))
    cfg = json.loads(lib.config_json or "{}") if lib else {}
    base, tok = cfg.get("base"), cfg.get("access_token")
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


def touch(db: Session, user_id: int, item_key: str, position: int,
          duration: int = 0, title: str = "", kind: str = "",
          completed: bool | None = None) -> None:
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
    if row.completed and not was:
        _plex_sync(db, item_key, True)
    elif was and not row.completed:
        _plex_sync(db, item_key, False)


def persist_session(db: Session, s: PlaybackSession, pos: int | None) -> None:
    """Volcar la posición de una sesión viva al estado de visionado (el
    trabajo de estimación y el stop() la usan)."""
    if not s.item_key or pos is None or pos < 0:
        return
    done = bool(s.duration_s and pos >= s.duration_s - _END_SLACK)
    touch(db, s.user_id, s.item_key, pos, s.duration_s, s.title,
          completed=done or None)


def mark_unwatched(db: Session, user_id: int, item_key: str,
                   kind: str = "", title: str = "") -> None:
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
    _plex_sync(db, item_key, False)


async def tick() -> None:
    """Una pasada: avanzar y persistir la posición estimada de las sesiones
    externas vivas; cerrar las que el aparato ya dejó (swipe, final, apagón)."""
    from . import playback
    if not (config.HA_URL and config.HA_TOKEN):
        return
    with Session(engine) as db:
        live = db.exec(select(PlaybackSession).where(
            PlaybackSession.state == "playing",
            PlaybackSession.item_key != "")).all()
    if not live:
        return
    try:
        states = await ha.get_states(config.HA_URL, config.HA_TOKEN)
    except ha.HAError:
        return
    st = {e["entity_id"]: (e.get("state", ""), e.get("attributes") or {})
          for e in states}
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
            state, attrs = st.get(sensor, ("", {}))
            if cfg.get("title_sensor"):
                title = st.get(cfg["title_sensor"], ("", {}))[0] or s.title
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
