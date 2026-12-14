"""vass/teleonline: the national XMLTV feed as the generic EPG for plugin
channels.

Parsing runs against a cut of the real feed (tests/fixtures/teleonline_sample.xml,
extracted from the orquestador's local copy); the store/window/lookup tests
build small feeds with times relative to now. The endpoints are exercised
with seeded rows, like test_tv_upcoming does with the Dispatcharr grid."""
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete, select

from vass import settings, teleonline
from vass.db import engine
from vass.routers import sources
from vass.teleonline import TeleProgramme, normalize

FIXTURE = Path(__file__).parent / "fixtures" / "teleonline_sample.xml"


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def _clean(db):
    """Each test owns the table: store() replaces everything anyway."""
    db.exec(delete(TeleProgramme))
    db.commit()
    yield
    db.exec(delete(TeleProgramme))
    db.commit()


def _rows(db):
    return db.exec(select(TeleProgramme)).all()


def _xtime(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%d%H%M%S %z")


def _feed(*progs: str) -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n'
            + "\n".join(progs) + "\n</tv>\n").encode()


def _prog(channel, start, stop, title="Title", desc="", category="", icon=""):
    body = ""
    if title:
        body += f"<title>{title}</title>"
    if desc:
        body += f"<desc>{desc}</desc>"
    if category:
        body += f"<category>{category}</category>"
    if icon:
        body += f'<icon src="{icon}"/>'
    return (f'<programme start="{_xtime(start)}" stop="{_xtime(stop)}" '
            f'channel="{channel}">{body}</programme>')


# --- channel mapping ---------------------------------------------------------

def test_normalize_strips_accents_and_rtve_play():
    assert normalize("  La 2 Cataluña ") == "la 2 cataluna"
    assert normalize("RTVE Play La Promesa") == "la promesa"
    assert normalize("Al cielo con ella RTVE Play") == "al cielo con ella"
    assert normalize("24h") == "24h"


def test_tele_id_maps_plugin_names():
    for name, tid in [("La 1", "La 1 HD"), ("la 1", "La 1 HD"),
                      ("La 2 Catalunya", "La 2 Cataluña"),
                      ("La 2 Cataluña", "La 2 Cataluña"),
                      ("24h", "24 Horas"), ("24 Horas", "24 Horas"),
                      ("RTVE Play La Promesa", "La Promesa"),
                      ("Conciertos", "Los Conciertos de Radio 3"),
                      ("Antena 3", "Antena 3 HD"), ("Cuatro", "Cuatro HD")]:
        assert teleonline.tele_id(name) == tid, name
    assert teleonline.tele_id("Canal Sin Mapear") is None
    assert teleonline.tele_id("") is None


# --- desc parsing ------------------------------------------------------------

def test_parse_desc_full_header():
    d = teleonline.parse_desc(
        "Información,Política | 2012 | TP | *6.0/10\n"
        "· Espacio semanal de servicio público.\n· País: España\n"
        "· Dirección: Miguel Ángel Sacaluga.")
    assert d["category"] == "Información,Política"
    assert d["year"] == "2012"
    assert d["rating"] == "6.0"
    assert d["synopsis"] == "Espacio semanal de servicio público."


def test_parse_desc_variants():
    # no year, no age: the rating alone still parses
    d = teleonline.parse_desc("Información,Informativo | *6.4/10\n· Edición.")
    assert (d["category"], d["year"], d["rating"]) == \
        ("Información,Informativo", "", "6.4")
    # Somos Cine style: year first, age as «+16», no rating
    d = teleonline.parse_desc("2026 | +16\n· Tomás es un fotógrafo.")
    assert (d["category"], d["year"], d["rating"]) == ("", "2026", "")
    assert d["synopsis"] == "Tomás es un fotógrafo."
    # bare desc: everything is the synopsis
    assert teleonline.parse_desc("· Programa por determinar...")["synopsis"] \
        == "Programa por determinar..."
    # comma decimal rating
    assert teleonline.parse_desc("Cine | 2000 | *7,5/10\n· X.")["rating"] == "7.5"
    assert teleonline.parse_desc("")["synopsis"] == ""


def test_parse_desc_never_loses_text():
    # a header we don't understand rides in the synopsis, not the bin
    d = teleonline.parse_desc("Rareza | Algo suelto\n· Sinopsis.")
    assert "Algo suelto" in d["synopsis"]
    assert "Sinopsis." in d["synopsis"]


def test_parse_real_fixture():
    """The cut of the real feed parses: known programmes with their episode
    synopses, credits stripped (unmapped channels are store's business, not
    the parser's)."""
    progs = list(teleonline._iter_programmes(FIXTURE.read_bytes()))
    assert len(progs) == 28                       # 7 channels × 4 programmes
    la1 = next(p for p in progs if p["channel"] == "La 1 HD"
               and p["title"] == "Noticias 24H")
    assert la1["year"] == "2021" and la1["rating"] == "6.2"
    assert la1["category"] == "Información,Informativo"
    assert la1["synopsis"].startswith("Noticias de los servicios")
    assert "País" not in la1["synopsis"]
    assert la1["icon"].startswith("https://")
    # Somos Cine: header without genres (and no <category> tag either) — the
    # credits bullets stay out of the synopsis
    thriller = next(p for p in progs if p["title"] == "Thriller Urubú")
    assert thriller["year"] == "2026" and thriller["rating"] == ""
    assert thriller["synopsis"].startswith("Tomás es un fotógrafo")
    assert "+16" not in thriller["synopsis"]
    assert "Reparto" not in thriller["synopsis"]


# --- store: window, mapped channels, purge ------------------------------------

def test_store_window_and_mapping(db):
    now = time.time()
    xml = _feed(
        _prog("La 1 HD", now + 60, now + 3600, "Ahora mismo",
              desc="Cine | 2024 | *7.0/10\n· Buenísimo."),
        _prog("La 1 HD", now - 87000, now - 86500, "De anteayer"),   # purged
        _prog("La 1 HD", now + 8 * 86400, now + 8 * 86400 + 60,
              "La semana que viene"),                                # too far
        _prog("Boing", now + 60, now + 3600, "Sin mapear"),          # unmapped
        _prog("Clan", now + 60, now + 3600, title=""),                # hollow
        _prog("Clan", now + 60, now + 30, "Hora rota"),              # stop<start
        _prog("Antena 3 HD", now - 3600, now + 3600, "En emisión"),  # on air
    )
    assert teleonline.store(xml) == 2
    assert {(r.channel, r.title) for r in _rows(db)} == \
        {("La 1 HD", "Ahora mismo"), ("Antena 3 HD", "En emisión")}
    r = next(x for x in _rows(db) if x.title == "Ahora mismo")
    assert r.year == "2024" and r.rating == "7.0"
    assert r.synopsis == "Buenísimo."
    assert teleonline.last_refresh(db) is not None


def test_store_replaces_previous_data(db):
    db.add(TeleProgramme(channel="La 1 HD", start=time.time() - 99999,
                         stop=time.time() - 90000, title="Purga al refresh"))
    db.commit()
    assert teleonline.store(_feed(_prog("La 1 HD", time.time(),
                                        time.time() + 60, "Nuevo"))) == 1
    assert [r.title for r in _rows(db)] == ["Nuevo"]


# --- lookups -------------------------------------------------------------------

def _seed(db):
    now = time.time()
    db.add_all([
        TeleProgramme(channel="La 1 HD", start=now - 600, stop=now + 1800,
                      title="Telediario 1", synopsis="Noticias."),
        TeleProgramme(channel="La 1 HD", start=now + 1800, stop=now + 3600,
                      title="Cine de barrio: El Espía", year="1990"),
        TeleProgramme(channel="La 2", start=now + 7200, stop=now + 8000,
                      title="EL ESPÍA."),                    # other spelling
        TeleProgramme(channel="La 2", start=now - 7200, stop=now - 6000,
                      title="El Espía"),                     # already aired
        TeleProgramme(channel="La 2", start=now + 9 * 86400,
                      stop=now + 9 * 86400 + 600, title="El Espía"),  # far
        TeleProgramme(channel="Clan", start=now + 500, stop=now + 900,
                      title="Otra Cosa"),
    ])
    db.commit()
    return now


def test_now_next(db):
    now = _seed(db)
    d = teleonline.now_next(db, "La 1", now)
    assert d["now"]["title"] == "Telediario 1"
    assert d["now"]["description"] == "Noticias."
    assert d["next"]["title"] == "Cine de barrio: El Espía"
    assert d["now"]["start"].endswith("Z") and d["now"]["end"].endswith("Z")
    # the plugin prefixes its fast-channel names with «RTVE Play»
    assert teleonline.now_next(db, "RTVE Play La 1", now)["now"]["title"] \
        == "Telediario 1"
    assert teleonline.now_next(db, "Canal Sin Mapear", now) is None
    assert teleonline.now_next(db, "Somos Cine", now) is None   # mapped, no data


def test_upcoming(db):
    _seed(db)
    # normalized-title match across channels, future only, inside the window
    out = teleonline.upcoming(db, "El Espía")
    assert [(x["channel"], x["title"]) for x in out] == [("La 2", "EL ESPÍA.")]
    assert out[0]["start"].endswith("Z")
    # the 9-days-ahead repeat only shows when asking that far
    assert len(teleonline.upcoming(db, "El Espía", days=30)) == 2
    assert teleonline.upcoming(db, "Nada de esto") == []
    assert teleonline.upcoming(db, "") == []


# --- refresh: stale-while-error --------------------------------------------------

async def test_refresh_keeps_old_data_on_failure(db, monkeypatch):
    _seed(db)
    before = len(_rows(db))

    async def boom():
        raise RuntimeError("feed down")
    monkeypatch.setattr(teleonline, "_download", boom)
    assert await teleonline.refresh() is None
    assert len(_rows(db)) == before


async def test_refresh_ok(db, monkeypatch):
    now = time.time()
    xml = _feed(_prog("La 1 HD", now, now + 60, "Recién bajado"))

    async def ok():
        return xml        # _download hands out the already-decompressed XML
    monkeypatch.setattr(teleonline, "_download", ok)
    assert await teleonline.refresh() == 1
    assert [r.title for r in _rows(db)] == ["Recién bajado"]
    assert teleonline.last_refresh(db) is not None


# --- endpoints -------------------------------------------------------------------

async def test_endpoint_now(db):
    now = _seed(db)
    out = await sources.tv_tele_now(channel="La 1", ts=now, user=None, db=db)
    assert out["now"]["title"] == "Telediario 1"
    assert out["next"]["title"] == "Cine de barrio: El Espía"
    with pytest.raises(HTTPException) as e:
        await sources.tv_tele_now(channel="Sin Mapear", ts=now,
                                  user=None, db=db)
    assert e.value.status_code == 404


async def test_endpoint_upcoming(db):
    _seed(db)
    out = await sources.tv_tele_upcoming(title="El Espía", days=7, limit=24,
                                         user=None, db=db)
    assert len(out["items"]) == 1
    first = out["items"][0]
    assert first["name"] == first["channel"]      # the row shows the channel
    assert first["start"].endswith("Z")


async def test_endpoints_off_behave_like_today(db):
    _seed(db)
    settings.save(db, {"teleEpgEnabled": False})
    try:
        with pytest.raises(HTTPException) as e:
            await sources.tv_tele_now(channel="La 1", ts=time.time(),
                                      user=None, db=db)
        assert e.value.status_code == 404
        out = await sources.tv_tele_upcoming(title="El Espía", days=7,
                                             limit=24, user=None, db=db)
        assert out == {"items": []}
    finally:
        settings.save(db, {"teleEpgEnabled": True})
