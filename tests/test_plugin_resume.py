"""«Continuar viendo» de plugin: el libro propio de VA y la doble fuente.

El contrato (lane va-yt, 18-dic; docs/plugins.md): las filas de sección
anuncian `progress_pct`/`resume_seconds`; el core lleva su propio libro
(`plugin:{provider}:{ref}` en watch_states) que registra lo visto AQUÍ
sea cual sea el plugin; al responder `section` y `detail` viaja la verdad
fusionada — el MAYOR de los dos manda, y un vídeo terminado aquí borra el
resume. La casilla `"discover": true` en una sección monta sus items en la
fila «Continuar viendo» de /api/discover conviviendo con Plex; sin la
bandera la sección no se consulta siquiera. Y la fila de resume del picker
(/api/watch/resume) no cambia: las filas del plugin entran por su puerta."""
import asyncio
import itertools
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, delete

from vass import discover, plugins as P, watch as W
from vass.auth import require_user
from vass.db import KV, User, WatchState, engine
from vass.routers import plugins as PR
from vass.routers import watch as WR

_c = itertools.count()


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def user(db):
    u = User(username=f"cv-{next(_c)}")
    db.add(u)
    db.commit()
    db.refresh(u)
    yield u
    db.exec(delete(WatchState).where(WatchState.user_id == u.id))
    r = db.get(KV, f"cwhide:{u.id}")
    if r:
        db.delete(r)
    db.delete(u)
    db.commit()


def seed(db, user_id, key, pos, dur=0, completed=False, title="Visto aquí",
         ago_min=1):
    """Una fila del libro de VA (lo que el corazón del reproductor escribe)."""
    w = WatchState(user_id=user_id, item_key=key, kind="movie", title=title,
                   position_s=pos, duration_s=dur, completed=completed,
                   updated_at=datetime.now(timezone.utc)
                   - timedelta(minutes=ago_min))
    db.add(w)
    db.commit()
    return w


# ---- el libro: item_key_of también conoce a los plugins ---------------------

def test_item_key_of_plugin():
    assert W.item_key_of({"kind": "plugin", "provider": "vass-youtube",
                          "ref": "yt:abc"}) == "plugin:vass-youtube:yt:abc"
    # sin alguna de las dos mitades no hay nada que clavear
    assert W.item_key_of({"kind": "plugin", "provider": "", "ref": "yt:a"}) == ""
    assert W.item_key_of({"kind": "plugin", "provider": "p", "ref": ""}) == ""


def test_plugin_key_parts():
    assert W.plugin_key_parts("plugin:vass-youtube:yt:abc") == ("vass-youtube", "yt:abc")
    assert W.plugin_key_parts("plex:1:42") is None
    assert W.plugin_key_parts("plugin:sin-ref") is None
    assert W.plugin_key_parts("") is None


# ---- la doble fuente: el mayor manda ----------------------------------------

def test_merged_announced_only():
    # la marca del proveedor pasa tal cual; los segundos salen de pct × dur
    assert W.merged_progress(None, 42, 0, 742) == (42, 312)
    assert W.merged_progress(None, 0, 311, 742) == (42, 311)
    # sin duración por ningún lado: el percent viaja solo, sin resume
    assert W.merged_progress(None, 42, 0, 0) == (42, 0)


def test_merged_local_wins_when_larger():
    row = SimpleNamespace(position_s=600, duration_s=742, completed=False)
    # YT dice 42 % (312 s), aquí vamos por 600 s: manda lo de aquí
    assert W.merged_progress(row, 42, 312, 742) == (81, 600)


def test_merged_announced_wins_when_larger():
    # visto fuera a 80 %, aquí lo dejamos a 10 %: manda la verdad de fuera
    row = SimpleNamespace(position_s=74, duration_s=742, completed=False)
    assert W.merged_progress(row, 80, 594, 742) == (80, 594)


def test_merged_completed_here_kills_the_resume():
    # visto aquí: sin barra, sin resume — aunque el proveedor lo liste a medias
    row = SimpleNamespace(position_s=742, duration_s=742, completed=True)
    assert W.merged_progress(row, 42, 312, 742) == (None, 0)


def test_merged_nothing_to_say():
    assert W.merged_progress(None, 0, 0, 0) == (None, None)
    assert W.merged_progress(None, None, None, None) == (None, None)


def test_graft_progress_over_items(db, user):
    seed(db, user.id, "plugin:tube:yt:grande", 600, 742)
    items = [
        {"ref": "yt:grande", "duration_ms": 742000, "progress_pct": 42,
         "resume_seconds": 312},          # el libro manda (600 > 312)
        {"ref": "yt:solo-anuncio", "duration_ms": 100000, "progress_pct": 30},
        {"ref": "yt:sin-nada", "duration_ms": 5000},   # sin marca: sin campos
    ]
    W.graft_progress(db, user.id, "tube", items)
    assert items[0]["progress_pct"] == 81 and items[0]["resume_seconds"] == 600
    assert items[1]["progress_pct"] == 30 and items[1]["resume_seconds"] == 30
    assert "progress_pct" not in items[2] and "resume_seconds" not in items[2]


def test_graft_completed_here_erases_the_marks(db, user):
    seed(db, user.id, "plugin:tube:yt:fin", 500, 500, completed=True)
    items = [{"ref": "yt:fin", "duration": 500, "progress_pct": 42,
              "resume_seconds": 210}]
    W.graft_progress(db, user.id, "tube", items)
    assert "progress_pct" not in items[0]
    assert "resume_seconds" not in items[0]


# ---- el picker no se entera: resume_items deja las filas del plugin fuera ---

def test_resume_row_ignores_plugin_rows(db, user):
    seed(db, user.id, "plugin:tube:yt:x", 300, 600)
    entries = asyncio.run(WR.resume_items(db, user.id, "es"))
    assert [e for e in entries if e["item_key"].startswith("plugin:")] == []


# ---- endpoints: section y detail llevan la verdad fusionada -----------------

class CvProvider:
    id = "tube"
    title = "Tube"

    def __init__(self, items=None, discover_flag=True):
        self._items = items if items is not None else [
            {"ref": "yt:a", "title": "A", "duration_ms": 100000},
            {"ref": "yt:b", "title": "B", "duration_ms": 100000,
             "progress_pct": 40},
        ]
        self._discover = discover_flag
        self.section_calls = 0

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"http://x/{ref}.mp4"}

    async def sections(self):
        s = {"id": "continuar-viendo", "title": "Continuar viendo"}
        if self._discover:
            s["discover"] = True
        return [s]

    async def section(self, section_id, limit, offset=0):
        self.section_calls += 1
        return self._items[:limit]

    async def detail(self, ref, page=0):
        return {"title": ref, "duration_ms": 100000}


def make_client(provider, monkeypatch, user_id):
    reg = P.Registry()
    info = P.PluginInfo(id="cv")
    reg.plugins["cv"] = info
    reg.add_provider("cv", provider, 1.0)
    monkeypatch.setattr(PR, "registry", reg)
    app = FastAPI()
    app.include_router(PR.api)
    app.dependency_overrides[require_user] = lambda: SimpleNamespace(id=user_id)
    return TestClient(app), reg


def test_section_endpoint_grafts_the_ledger(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 70, 100)   # 70 % visto aquí
    prov = CvProvider()
    client, _ = make_client(prov, monkeypatch, user.id)
    r = client.get("/api/plugins/cv/section",
                   params={"provider": "tube", "id": "continuar-viendo"})
    assert r.status_code == 200
    items = {i["ref"]: i for i in r.json()["items"]}
    # lo de aquí manda sobre el silencio del proveedor
    assert items["yt:a"]["progress_pct"] == 70
    assert items["yt:a"]["resume_seconds"] == 70
    # la marca del proveedor pasa cuando no hay libro
    assert items["yt:b"]["progress_pct"] == 40


def test_detail_endpoint_grafts_the_resume(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 55, 100)
    client, _ = make_client(CvProvider(), monkeypatch, user.id)
    r = client.get("/api/plugins/cv/detail",
                   params={"provider": "tube", "ref": "yt:a"})
    assert r.status_code == 200
    card = r.json()
    assert card["resume_seconds"] == 55 and card["progress_pct"] == 55


def test_detail_completed_here_has_no_resume(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 100, 100, completed=True)
    client, _ = make_client(CvProvider(), monkeypatch, user.id)
    card = client.get("/api/plugins/cv/detail",
                      params={"provider": "tube", "ref": "yt:a"}).json()
    assert "resume_seconds" not in card


# ---- Discover: la casilla `discover` presta la sección a la fila cont -------

class FakeRegistry:
    """Lo que discover pregunta al registro para la fila cont: quién declara
    secciones, cuáles llevan la bandera, y qué responden."""

    def __init__(self, provider, flag=True):
        self.provider = provider
        self.flag = flag
        self.section_calls = 0

    def section_sources(self):
        return [{"id": self.provider.id, "title": self.provider.title,
                 "plugin": "Tube Plugin", "plugin_id": "cv"}]

    def cont_sources(self):
        # el registro real ya filtra al que se declara fuera: la imitación
        # hace lo mismo
        if getattr(self.provider, "continue_watching", True) is False:
            return []
        return [{"id": self.provider.id, "title": self.provider.title,
                 "plugin": "Tube Plugin", "plugin_id": "cv",
                 "has_sections": True}]

    async def sections(self, provider_id):
        s = {"id": "continuar-viendo", "title": "Continuar viendo"}
        if self.flag:
            s["discover"] = True
        return [s]

    async def section(self, provider_id, sid, limit, offset=0):
        self.section_calls += 1
        return self.provider._items[:limit]

    async def detail(self, provider_id, ref, page=0):
        return {"title": ref, "poster": "http://x/poster.jpg"}


async def _cont(db, user_id, monkeypatch, provider, flag=True):
    lang = f"cv{next(_c)}"
    monkeypatch.setattr(discover, "registry", FakeRegistry(provider, flag))
    items = await discover.cont_items(db, user_id, lang)
    return items


async def test_cont_mounts_declared_section(db, user, monkeypatch):
    prov = CvProvider(items=[
        {"ref": "yt:a", "title": "A medias", "poster": "http://x/a.jpg",
         "duration_ms": 100000, "progress_pct": 40, "resume_seconds": 40,
         "channel": "Canal Z"},
        {"ref": "yt:fresco", "title": "Sin marca", "duration_ms": 100000},
    ])
    items = await _cont(db, user.id, monkeypatch, prov)
    by_ref = {i["action"]["target"]["ref"]: i for i in items}
    a = by_ref["yt:a"]
    assert a["title"] == "A medias" and a["subtitle"] == "Canal Z"
    assert a["poster_url"] == "http://x/a.jpg"
    assert a["progress"] == pytest.approx(0.4)
    assert a["action"]["start"] == 40
    assert a["action"]["target"]["kind"] == "plugin"
    assert a["action"]["target"]["provider"] == "tube"
    assert a["item_key"] == "plugin:tube:yt:a"
    assert a["source"] == "plugin" and a["source_name"] == "Tube Plugin"
    # la web abre la ficha del plugin con el resume encima
    assert a["detail"] == {"page": "plugin", "plugin": "cv",
                           "provider": "tube", "ref": "yt:a", "rs": 40}
    assert a["duration"] == 100


async def test_cont_without_the_flag_the_section_is_not_even_asked(db, user, monkeypatch):
    prov = CvProvider()
    items = await _cont(db, user.id, monkeypatch, prov, flag=False)
    assert items == []
    assert prov.section_calls == 0        # casilla OFF: cero llamadas, cero cambios


async def test_cont_merges_local_over_announced(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 80, 100)   # aquí vamos más lejos
    prov = CvProvider(items=[{"ref": "yt:a", "title": "A",
                              "duration_ms": 100000, "progress_pct": 40,
                              "resume_seconds": 40}])
    items = await _cont(db, user.id, monkeypatch, prov)
    assert len(items) == 1
    assert items[0]["progress"] == pytest.approx(0.8)
    assert items[0]["action"]["start"] == 80


async def test_cont_watched_here_rides_though_the_provider_does_not_list_it(db, user, monkeypatch):
    # «visto también aquí» AUNQUE YT aún no lo haya marcado: el libro solo
    # basta para montar la fila (con la casilla ON)
    seed(db, user.id, "plugin:tube:yt:solo-libro", 200, 600, title="Visto aquí")
    prov = CvProvider(items=[])
    items = await _cont(db, user.id, monkeypatch, prov)
    assert len(items) == 1
    it = items[0]
    assert it["item_key"] == "plugin:tube:yt:solo-libro"
    assert it["title"] == "Visto aquí"
    assert it["action"]["target"]["ref"] == "yt:solo-libro"
    assert it["action"]["start"] == 200
    assert it["progress"] == pytest.approx(0.33, abs=0.001)


async def test_cont_finished_here_is_out(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 100, 100, completed=True)
    prov = CvProvider(items=[{"ref": "yt:a", "title": "A",
                              "duration_ms": 100000, "progress_pct": 40}])
    assert await _cont(db, user.id, monkeypatch, prov) == []


async def test_cont_hidden_stays_out(db, user, monkeypatch):
    seed(db, user.id, "plugin:tube:yt:a", 80, 100)
    now = int(datetime.now(timezone.utc).timestamp())
    db.add(KV(key=f"cwhide:{user.id}",
              value=json.dumps({"plugin:tube:yt:a": now})))
    db.commit()
    prov = CvProvider(items=[{"ref": "yt:a", "title": "A",
                              "duration_ms": 100000, "progress_pct": 40}])
    assert await _cont(db, user.id, monkeypatch, prov) == []


async def test_cont_nearly_finished_counts_as_watched(db, user, monkeypatch):
    # la misma regla de siempre: a dos minutos del final ya es visto
    seed(db, user.id, "plugin:tube:yt:casi", 590, 600)
    prov = CvProvider(items=[])
    assert await _cont(db, user.id, monkeypatch, prov) == []


# ---- la casilla del plugin: `continue_watching` (por defecto sí) --------------

class PlainProvider:
    """Un plugin VOD de a pie (como va-movistar o va-pluto): no habla el
    contrato de hub, solo browse/resolve. Aun así presta su libro."""
    id = "cine"
    title = "Cine"

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"http://x/{ref}.mp4"}


class OptOutProvider(PlainProvider):
    id = "noaparezco"
    continue_watching = False


def _reg(provider):
    reg = P.Registry()
    info = P.PluginInfo(id="pl")
    reg.plugins["pl"] = info
    reg.add_provider("pl", provider, 1.0)
    return reg


def test_cont_sources_default_yes_and_has_sections():
    reg = _reg(PlainProvider())
    srcs = reg.cont_sources()
    assert [s["id"] for s in srcs] == ["cine"]
    assert srcs[0]["has_sections"] is False      # sin hub: solo el libro
    reg2 = _reg(CvProvider())
    assert reg2.cont_sources()[0]["has_sections"] is True


def test_cont_sources_respects_the_opt_out():
    reg = _reg(OptOutProvider())
    assert reg.cont_sources() == []
    # y el hub sigue existiendo si un día lo quiere: la casilla es del cont
    assert [s["id"] for s in reg.section_sources()] == []


async def test_cont_plain_plugin_lends_its_ledger(db, user, monkeypatch):
    # el caso del dueño: Movistar/Pluto sin sección alguna, y su media
    # película aparece en «Seguir viendo» sin que el plugin mueva un dedo
    seed(db, user.id, "plugin:cine:movie:42", 300, 600, title="La luz")
    monkeypatch.setattr(discover, "registry", _reg(PlainProvider()))
    items = await discover.cont_items(db, user.id, "es")
    assert len(items) == 1
    it = items[0]
    assert it["title"] == "La luz"
    assert it["action"]["target"] == {"kind": "plugin", "provider": "cine",
                                      "ref": "movie:42"}
    assert it["action"]["start"] == 300


async def test_cont_opt_out_plugin_stays_out_even_with_a_ledger(db, user, monkeypatch):
    seed(db, user.id, "plugin:noaparezco:v1", 300, 600)
    monkeypatch.setattr(discover, "registry", _reg(OptOutProvider()))
    assert await discover.cont_items(db, user.id, "es") == []


async def test_cont_live_refs_never_ride(db, user, monkeypatch):
    # el corazón del directo también escribe el libro: la fila es VOD only
    seed(db, user.id, "plugin:cine:live:la1", 300, 600, title="La 1")
    seed(db, user.id, "plugin:cine:vod:9", 300, 600, title="Película")
    monkeypatch.setattr(discover, "registry", _reg(PlainProvider()))
    items = await discover.cont_items(db, user.id, "es")
    assert [i["action"]["target"]["ref"] for i in items] == ["vod:9"]


async def test_cont_live_refs_never_ride_announced(db, user, monkeypatch):
    prov = CvProvider(items=[{"ref": "live:la1", "title": "Directo",
                              "duration_ms": 100000},
                             {"ref": "vod:9", "title": "VOD",
                              "duration_ms": 100000}])
    items = await _cont(db, user.id, monkeypatch, prov)
    assert [i["action"]["target"]["ref"] for i in items] == ["vod:9"]


# ---- la imagen del libro: el corazón la trae, la ficha la completa ------------

def test_touch_stores_the_thumb(db, user):
    W.touch(db, user.id, "plugin:cine:vod:9", 100, 600, title="X",
            thumb="http://x/p.jpg")
    w = db.get(WatchState, (user.id, "plugin:cine:vod:9"))
    assert w.thumb == "http://x/p.jpg"
    # un corazón sin imagen no borra la guardada
    W.touch(db, user.id, "plugin:cine:vod:9", 200, 600)
    db.refresh(w)
    assert w.thumb == "http://x/p.jpg"


async def test_cont_ledger_thumb_travels(db, user, monkeypatch):
    w = seed(db, user.id, "plugin:cine:vod:1", 300, 600, title="Con cartel")
    w.thumb = "http://x/uno.jpg"
    db.add(w)
    db.commit()
    monkeypatch.setattr(discover, "registry", _reg(PlainProvider()))
    items = await discover.cont_items(db, user.id, "es")
    assert items[0]["poster_url"] == "http://x/uno.jpg"


async def test_cont_backfills_the_poster_from_the_card(db, user, monkeypatch):
    # la fila vieja no tiene imagen: la ficha del plugin la da UNA vez y el
    # libro la guarda para siempre
    seed(db, user.id, "plugin:tube:yt:sin-cartel", 200, 600)
    monkeypatch.setattr(discover, "registry", FakeRegistry(CvProvider(items=[])))
    items = await discover.cont_items(db, user.id, "es")
    assert items[0]["poster_url"] == "http://x/poster.jpg"
    w = db.get(WatchState, (user.id, "plugin:tube:yt:sin-cartel"))
    assert w.thumb == "http://x/poster.jpg"


async def test_cont_announced_row_borrows_the_ledger_thumb(db, user, monkeypatch):
    # la sección del proveedor lista sin arte, pero el libro lo vio aquí:
    # la fila viste la imagen que el corazón trajo
    w = seed(db, user.id, "plugin:tube:yt:a", 40, 100)
    w.thumb = "http://x/del-libro.jpg"
    db.add(w)
    db.commit()
    prov = CvProvider(items=[{"ref": "yt:a", "title": "A",
                              "duration_ms": 100000}])
    items = await _cont(db, user.id, monkeypatch, prov)
    assert items[0]["poster_url"] == "http://x/del-libro.jpg"


def test_cont_sources_owner_switch_per_provider():
    # el dueño también puede decir que no: el interruptor de la ficha
    reg = _reg(PlainProvider())
    assert [s["id"] for s in reg.cont_sources()] == ["cine"]
    reg.set_provider_cont("cine", False)
    try:
        assert reg.cont_sources() == []
        # y la ficha lo refleja para pintar el interruptor
        st = next(p for p in reg.status() if p["id"] == "pl")
        det = next(d for d in st["providers_detail"] if d["id"] == "cine")
        assert det["cont"] is False and det["enabled"] is True
    finally:
        reg.set_provider_cont("cine", True)
    assert [s["id"] for s in reg.cont_sources()] == ["cine"]


def test_cont_sources_plugin_optout_hides_the_switch():
    # continue_watching = False es el no del plugin: no hay interruptor que
    # levantar (providers_detail lleva cont: None)
    reg = _reg(OptOutProvider())
    st = next(p for p in reg.status() if p["id"] == "pl")
    det = next(d for d in st["providers_detail"] if d["id"] == "noaparezco")
    assert det["cont"] is None
