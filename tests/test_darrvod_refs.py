"""The Dispatcharr VOD refs: a plain ratingKey is the SERIES, an episode
rides namespaced (`e|`).

The owner's live case (20-dic): the Fariña ficha (series 15 in the catalog)
opened wearing Absentia — the detail used to try the EPISODES table first
and episode 15 is a real row of another show: the ids of the two tables
collide and the guess dressed the wrong card (title «Orden de búsqueda»,
another show's poster, no cast, no related). The contract now:

* a plain numeric ratingKey is the series — the grid's identity;
* an episode ref carries the `e|` prefix (children/leaves hand it out,
  the watch keys follow it, the resume row reads it);
* a missing `e|` episode is a 404, never a silent series;
* a legacy bare key that isn't a series still finds its episode;
* the TMDB guid rides with the card (an episode borrows its show's card),
  which is what lets the web hang cast-with-photos and «similares» on it.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlmodel import Session

from vass import darrvod, metadata
from vass.db import Library, Source, engine

SERIES = {"id": 15, "name": "Fariña", "year": 2022, "uuid": "u-farina",
          "description": "El contrabando de gallego.", "episode_count": 26,
          "genre": "Crime", "created_at": "2025-01-01T00:00:00Z",
          "logo": {"url": "http://x/farina.jpg"}}
# episode 15: the real collision the owner walked into (Absentia S02E05,
# «Orden de búsqueda» is that episode's title)
EP15 = {"id": 15, "name": "Absentia - Orden de búsqueda", "uuid": "u-e15",
        "season_number": 2, "episode_number": 5, "duration_secs": 2500,
        "created_at": "2025-01-01T00:00:00Z",
        "series": {"id": 77, "name": "Absentia", "uuid": "u-absentia",
                   "logo": {"url": "http://x/absentia.jpg"}}}
FARINA_EPS = [
    {"id": 101, "name": "Episodio 1", "season_number": 1, "episode_number": 1,
     "uuid": "u-f1", "series": SERIES},
    {"id": 102, "name": "Episodio 2", "season_number": 1, "episode_number": 2,
     "uuid": "u-f2", "series": SERIES},
    {"id": 103, "name": "Episodio 1", "season_number": 2, "episode_number": 1,
     "uuid": "u-f3", "series": SERIES},
]
# a legacy watch key could store a bare episode number whose series id
# doesn't exist: the episode still has to answer
EP40 = {"id": 40, "name": "Episodio 40", "season_number": 1,
        "episode_number": 40, "uuid": "u-e40",
        "series": {"id": 77, "name": "Absentia", "uuid": "u-absentia"}}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        body, code = None, 200
        if path == "/api/vod/series/15/":
            body = SERIES
        elif path == "/api/vod/series/15/episodes/":
            body = {"results": FARINA_EPS}
        elif path == "/api/vod/episodes/15/":
            body = EP15
        elif path == "/api/vod/episodes/40/":
            body = EP40
        else:
            code, body = 404, {"detail": "not found"}
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):       # quiet tests
        pass


@pytest.fixture(scope="module")
def darr_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = __import__("threading").Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()


@pytest.fixture()
def db():
    with Session(engine) as s:
        yield s


@pytest.fixture()
def lib(db, darr_server, monkeypatch):
    """A Dispatcharr source with its series library, no TMDB, no probing:
    these tests are about which row a ref opens, not about the dressing."""
    src = Source(kind="dispatcharr", name="darr-refs-test",
                 config_json=json.dumps({"url": f"http://127.0.0.1:{darr_server.server_port}",
                                         "token": "t"}))
    db.add(src)
    db.commit()
    db.refresh(src)
    lib = Library(source_id=src.id, source_key="vod:tv",
                  title="D Series", kind="show", added=True,
                  config_json="{}")
    db.add(lib)
    db.commit()
    db.refresh(lib)
    monkeypatch.setattr(metadata, "tmdb_configured", lambda: False)

    async def no_probe(*a, **k):
        return None
    monkeypatch.setattr(darrvod, "probe", no_probe)
    yield lib
    db.delete(lib)
    db.delete(src)
    db.commit()


# --- the detail: which row does a ref open -----------------------------------

async def test_plain_ref_is_the_series_not_a_colliding_episode(db, lib):
    d = await darrvod.detail(db, lib, "15", "es")
    assert d["kind"] == "show"
    assert d["title"] == "Fariña"          # not Absentia's «Orden de búsqueda»
    assert d["ratingKey"] == "15"


async def test_namespaced_ref_opens_the_episode(db, lib):
    d = await darrvod.detail(db, lib, "e|15", "es")
    assert d["kind"] == "episode"
    assert d["title"] == "Orden de búsqueda"
    assert d["ratingKey"] == "e|15"
    assert d["grandparentRatingKey"] == "77"


async def test_missing_episode_ref_is_a_404_not_a_series(db, lib):
    with pytest.raises(ValueError):
        await darrvod.detail(db, lib, "e|9999", "es")


async def test_missing_series_ref_raises(db, lib):
    with pytest.raises(ValueError):
        await darrvod.detail(db, lib, "9999", "es")


# --- children and leaves hand out the namespaced episode refs ----------------

async def test_children_seasons_then_namespaced_episodes(db, lib):
    seasons = await darrvod.children(db, lib, "15", "es")
    assert [s["parentIndex"] for s in seasons] == [1, 2]
    eps = await darrvod.children(db, lib, "s|15|1", "es")
    assert [e["ratingKey"] for e in eps] == ["e|101", "e|102"]


async def test_leaves_all_episodes_namespaced(db, lib):
    eps = await darrvod.leaves(db, lib, "15", "es")
    assert [e["ratingKey"] for e in eps] == ["e|101", "e|102", "e|103"]


# --- the resume row: the watch key decides ------------------------------------

async def test_resume_plain_key_prefers_the_series(db, lib):
    d = await darrvod.resume_info(db, lib, "15")
    assert d["title"] == "Fariña"


async def test_resume_namespaced_episode(db, lib):
    d = await darrvod.resume_info(db, lib, "e|15")
    assert d["title"] == "Orden de búsqueda"
    assert d["grandparentTitle"] == "Absentia"


async def test_resume_legacy_bare_episode_when_no_series_collides(db, lib):
    # a key stored before the refs were namespaced: no series 40 exists,
    # the episode gets its turn and the row keeps telling the truth
    d = await darrvod.resume_info(db, lib, "40")
    assert d["title"] == "Episodio 40"


# --- the TMDB guid rides with the card (the web's furniture hangs on it) ------

async def test_detail_guids_come_from_the_show_card(db, lib, monkeypatch):
    async def fake_enrich(db_, uuid, kind, title, year, lang):
        return {"tmdb_id": 1234, "title": title, "poster": "", "backdrop": "",
                "overview": "", "genres": [], "rating": 8.0, "cast": []}
    monkeypatch.setattr(darrvod, "enrich", fake_enrich)
    d = await darrvod.detail(db, lib, "15", "es")
    assert d["guids"] == ["tmdb://1234"]
    # the episode borrows its show's card: the router's own fallback reads
    # the episode uuid, which knows nothing
    e = await darrvod.detail(db, lib, "e|15", "es")
    assert e["guids"] == ["tmdb://1234"]
