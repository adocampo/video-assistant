"""The reserved /player prefix (experimental web player pages).

The flag is off by default and the SPA catch-all must never swallow the
reserved routes into index.html: when disabled everything under /player
404s, and when enabled the demo page and the per-launch pages answer —
from V4 on both serve the SAME built player page (its script claims the
order, shows the approval code and plays once the owner approves), and the
route itself never carries order data. The flow API's own behaviour is
tested in test_webplayer_flow.py.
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


def test_launch_page_serves_the_built_page(client, built):
    # V4: the shell became the real player page — the SAME built page the
    # demo serves, which claims the order in its script. The route itself
    # carries no order data (no title, no ref, no manifest, no license) and
    # is not the SPA.
    from sqlmodel import Session
    from vass.db import engine
    with Session(engine) as db:
        lid = _make_order(db).launch_id
    r = client.get(f"/player/r/{lid}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "La luz secreta" not in r.text
    assert "vod:1" not in r.text
    assert 'id="app"' not in r.text


def test_launch_page_is_the_demo_page(client, built):
    # one built page for both modes: the script picks demo vs launch from
    # the pathname (pageMode), so the launch route serves the same file
    r1 = client.get("/player/demo")
    r2 = client.get("/player/r/" + "11111111-2222-3333-4444-555555555555")
    assert r1.status_code == r2.status_code == 200


def test_launch_page_unknown_uuid_is_the_page_not_a_leak(client, built):
    # an id that was never an order: the route answers with the page (it
    # knows nothing about orders); the flow API is what says 404
    import uuid
    lid = str(uuid.uuid4())
    assert client.get(f"/player/r/{lid}").status_code == 200
    assert client.get(f"/api/webplayer/{lid}/state").status_code == 404


def test_launch_page_flag_off(client, monkeypatch):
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
