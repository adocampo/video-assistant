"""The reserved /player prefix (experimental web player pages).

The flag is off by default and the SPA catch-all must never swallow the
reserved routes into index.html: when disabled everything under /player
404s, and when enabled the demo page and the per-launch shells answer —
the shells with the order's state and no content data.
"""
import pytest
from fastapi.testclient import TestClient

from vass import config
from vass.routers import webplayer

PAGE = "<!doctype html><html><body><video id=video playsinline></video>" \
       "<script src=/assets/player-DEADBEEF.js></script></body></html>"


@pytest.fixture()
def client():
    from vass.server import app
    return TestClient(app)


@pytest.fixture()
def built(monkeypatch, tmp_path):
    """flag on + a built player page where the router looks for it"""
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    f = tmp_path / "player.html"
    f.write_text(PAGE)
    monkeypatch.setattr(webplayer, "PLAYER_HTML", f)


@pytest.fixture(autouse=True)
def _clean_shell_orders():
    """the shell tests create orders under a player id no real player
    wears; they die after each test so the shared test DB stays clean"""
    yield
    from sqlmodel import Session, delete
    from vass.db import WebLaunch, engine
    with Session(engine) as db:
        db.exec(delete(WebLaunch).where(WebLaunch.player_id == 999999))
        db.commit()


def test_flag_off_by_default():
    assert config.WEBPLAYER_ENABLED is False


def test_demo_404_when_disabled(client, monkeypatch):
    # the regression this guards: the SPA catch-all answering index.html 200
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", False)
    r = client.get("/player/demo")
    assert r.status_code == 404
    assert "video" not in r.text.lower()


def test_prefix_404_when_disabled(client, monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", False)
    for path in ("/player/whatever", "/player/r/abc123", "/player/demo/x"):
        assert client.get(path).status_code == 404, path


def test_demo_serves_the_page(client, built):
    r = client.get("/player/demo")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp
    assert "playsinline" in r.text
    assert 'id="app"' not in r.text          # the SPA must not leak in


def test_demo_503_when_not_built(client, monkeypatch):
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", True)
    monkeypatch.setattr(webplayer, "PLAYER_HTML",
                        webplayer.STATIC_DIR / "definitely-not-built.html")
    assert client.get("/player/demo").status_code == 503


def test_launch_shell_reserved(client, built):
    # an id that is not a UUID was never an order: 404 (the SPA must not
    # answer it either)
    assert client.get("/player/r/abc123").status_code == 404


def _make_order(db, state="opening", error="", expired=False):
    import uuid
    from datetime import timedelta
    from vass.db import WebLaunch, utcnow
    o = WebLaunch(launch_id=str(uuid.uuid4()), user_id=1,
                  # a player id no real player wears: shell tests must not
                  # collide with order tests
                  player_id=999999, title="La luz secreta",
                  item_ref="plugin:movi:vod:1", state=state, error=error,
                  expires_at=(utcnow() - timedelta(seconds=1) if expired
                              else utcnow() + timedelta(seconds=30)))
    db.add(o)
    db.commit()
    return o


def test_launch_shell_active_shows_state_and_no_content(client, built):
    from sqlmodel import Session
    from vass.db import engine
    with Session(engine) as db:
        o = _make_order(db)
        lid = o.launch_id
    r = client.get(f"/player/r/{lid}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "Opening" in r.text
    # the public shell carries NO content data (V2 §: no title, no ref, no
    # manifest, no license) and is not the SPA
    assert "La luz secreta" not in r.text
    assert "vod:1" not in r.text
    assert 'id="app"' not in r.text
    assert "<script" not in r.text
    # the order id rides along: it helps the owner's diagnosis, and it
    # identifies without granting access
    assert lid in r.text


def test_launch_shell_expired_is_a_final_message(client, built):
    from sqlmodel import Session
    from vass.db import WebLaunch, engine
    with Session(engine) as db:
        lid = _make_order(db, expired=True).launch_id
    r = client.get(f"/player/r/{lid}")
    assert r.status_code == 200
    assert "expired" in r.text.lower()
    # the lazy sweep retired it: the destination is free again
    with Session(engine) as db:
        o = db.get(WebLaunch, lid)
        assert o.state == "error" and o.error == "expired"


def test_launch_shell_finished_order(client, built):
    from sqlmodel import Session
    from vass.db import engine
    with Session(engine) as db:
        lid = _make_order(db, state="stopped").launch_id
    r = client.get(f"/player/r/{lid}")
    assert r.status_code == 200
    assert "No longer active" in r.text
    assert "finished" in r.text.lower()


def test_launch_shell_error_keeps_its_reason(client, built):
    from sqlmodel import Session
    from vass.db import engine
    with Session(engine) as db:
        lid = _make_order(db, state="error",
                          error="launch failed: addon offline").launch_id
    r = client.get(f"/player/r/{lid}")
    assert r.status_code == 200
    assert "addon offline" in r.text


def test_launch_shell_unknown_id_404s(client, built):
    import uuid
    assert client.get(f"/player/r/{uuid.uuid4()}").status_code == 404


def test_launch_shell_flag_off(client, monkeypatch):
    import uuid
    monkeypatch.setattr(config, "WEBPLAYER_ENABLED", False)
    assert client.get(f"/player/r/{uuid.uuid4()}").status_code == 404


def test_query_params_change_nothing(client, built):
    # the page takes no parameters: no external URL rides in on the query
    assert client.get("/player/demo?url=https://evil.example/x").status_code == 200


def test_spa_catch_all_survives(client):
    # the shield must not eat the SPA: unknown paths still get index.html
    from vass.server import STATIC_DIR
    if not (STATIC_DIR / "index.html").is_file():
        pytest.skip("SPA not built in this tree")
    r = client.get("/movies")
    assert r.status_code == 200
    assert "assets" in r.text
