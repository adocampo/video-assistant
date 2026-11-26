"""Auto-remedio: cuando un aparato se traga un directo y escupe un error, VA
lo relanza él solo ya normalizado — sin que nadie tenga que ir a la web a
volver a darle a play.

El Show (y cualquier aparato con sensor de error en HA) deja en su
`error_sensor` el motivo del rechazo («invalid data found when processing
input», «there is no video in it»…). El trabajo de watch llama aquí cada 20 s
con los estados ya leídos: si una sesión viva en directo estrena error y el
aparato no está reproduciendo, re-resolvemos con `force_proxy` (proxy en Plex,
stream=va en ficheros, horno en VOD), relanzamos y apuntamos una mina en
landmines para que la próxima vez esa combinación nazca ya normalizada y el
aparato no pase por el error ni una vez.

Reglas para no liarla:
- una sola reparación por sesión (si el remedio también falla, se ve el error
  y ya; no hay bucles);
- nunca se repara mientras el aparato dice playing/buffering/paused/loading;
- el sensor de error es pegajoso y repite texto, así que el disparo exige que
  el error sea FRESCO (su `last_updated` es posterior al arranque de la
  sesión) o que el aparato no haya entrado en reproducción NUNCA en esta
  sesión: un error viejo con el aparato ya jugando (o al que el usuario
  mandó parar tras jugar) no es nuestro y no se toca;
- si al relanzar la resolución sale la misma URL, no hay nada que arreglar.
"""
import json
import logging
import time
from datetime import datetime

import anyio
from sqlmodel import Session, select

from . import config, landmines, players, playback
from .db import Library, PlaybackSession, Player, Source, engine

log = logging.getLogger("va.autoheal")

# sesiones que ya se repararon / a las que se vio reproducir alguna vez
_healed: set[int] = set()
_seen_live: set[int] = set()
_GRACE_S = 12          # margen tras el play: el aparato bufferiza antes de fallar
_LIVE = ("playing", "buffering", "paused", "loading")


async def _signature(db: Session, target: dict) -> tuple[str, str]:
    """(contenedor, códec de vídeo) del target, para la mina aprendida.
    Best effort: sin datos no se aprende, pero el remedio igual se intenta."""
    kind = target.get("kind")
    try:
        if kind == "file":
            from pathlib import Path
            from . import fsutil
            src = db.get(Source, int(target["src_id"]))
            if not src:
                return "", ""
            cfg = json.loads(src.config_json or "{}")
            root = Path(cfg["path"]) if src.kind == "local" \
                else fsutil.mount_point(src.id)
            real = fsutil.safe_join(root, str(target["path"]).strip("/"))
            av = await anyio.to_thread.run_sync(playback.probe_av, real)
            return av.get("container") or "", av.get("video") or ""
        if kind == "plex":
            from . import plex
            from .routers.plex import client_id
            lib = db.get(Library, int(target["lib_id"]))
            if not lib:
                return "", ""
            cfg = json.loads(lib.config_json or "{}")
            d = await plex.get_item(cfg["base"], cfg["access_token"],
                                    client_id(), str(target["rating_key"]))
            media = (d.get("media") or [{}])[0]
            part = (media.get("parts") or [{}])[0]
            return (players.norm_container(part.get("container") or ""),
                    media.get("videoCodec") or "")
        if kind == "darrvod":
            from . import darrvod
            src = db.get(Source, int(target["src_id"]))
            if not src:
                return "", ""
            pr = await darrvod.probe(db, src, target.get("ctype") or "movie",
                                     target["uuid"])
            return "mkv", ((pr or {}).get("video") or {}).get("codec") or ""
    except Exception:          # noqa: BLE001 — aprender es opcional
        pass
    return "", ""


async def tick(states: dict) -> None:
    """states: entity_id → (state, attributes, last_updated), como arma watch.
    """
    if not (config.HA_URL and config.HA_TOKEN):
        return
    with Session(engine) as db:
        live = db.exec(select(PlaybackSession).where(
            PlaybackSession.state == "playing")).all()
    ids = {s.id for s in live}
    # sesiones ya cerradas: fuera su historial (una sesión nueva empieza limpia)
    _healed.intersection_update(ids)
    _seen_live.intersection_update(ids)
    if not live:
        return
    with Session(engine) as db:
        for s in live:
            p = db.get(Player, s.player_id)
            if not p or p.kind == "browser":
                continue
            cfg = players.config_of(p)
            err_ent = cfg.get("error_sensor")
            if not err_ent:
                continue       # aparato sin forma de contarnos sus penas
            state = states.get(cfg.get("state_sensor")
                               or cfg.get("media_player_entity") or "",
                               ("", {}, ""))[0]
            err_state, _attrs, err_when = states.get(err_ent, ("", {}, ""))
            err = err_state or ""
            if state in _LIVE:
                _seen_live.add(s.id)
            if not err or s.id in _healed:
                continue
            if state in _LIVE:
                continue       # está reproduciendo (o re-bufferizando): no es un fallo
            if (time.time() - s.started_at.timestamp()) < _GRACE_S:
                continue       # dale tiempo de fallar de verdad
            # ¿el error es de esta sesión? El sensor es pegajoso: o ha cambiado
            # después de arrancar (fresh), o el aparato nunca llegó a jugar —
            # si jugó y el error es viejo, lo paró alguien y no es cosa nuestra
            fresh = False
            try:
                fresh = datetime.fromisoformat(err_when) >= s.started_at
            except (TypeError, ValueError):
                pass
            if not fresh and s.id in _seen_live:
                continue
            target = playback._target_from_ref(s.item_ref or "")
            if not target or target.get("kind") not in ("plex", "file", "darrvod"):
                continue
            # apunta la mina antes de relanzar: si el remedio también falla,
            # al menos la próxima nace normalizada
            cont, vcodec = await _signature(db, target)
            landmines.learn(p.kind, cont, vcodec)
            try:
                r = await playback.resolve(db, None, target, p, "", "",
                                           None, force_proxy=True)
            except Exception as e:       # noqa: BLE001
                log.warning("autoheal «%s»: no se pudo re-resolver (%s)",
                            s.title, e)
                _healed.add(s.id)
                continue
            if not r.get("url") or r["url"] == s.stream_url:
                _healed.add(s.id)        # ya iba normalizada: nada que remediar
                continue
            if s.position_s > 30:
                r["url"] = playback._with_start(r["url"], s.position_s)
            try:
                await playback._launch_on_ha(p, r["url"], s.title)
            except Exception as e:       # noqa: BLE001
                log.warning("autoheal «%s»: el relanzamiento falló (%s)",
                            s.title, e)
                _healed.add(s.id)
                continue
            s.stream_url = r["url"]
            s.via_proxy = True
            db.add(s)
            db.commit()
            _healed.add(s.id)
            if s.position_s > 30:
                playback.prime_pos(p.id, s.title, s.position_s)
            log.info("autoheal: «%s» en %s falló en directo (%s) → relanzada "
                     "normalizada", s.title, p.name, err[:80])
