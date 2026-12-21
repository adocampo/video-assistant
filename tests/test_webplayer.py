"""V1: the reserved /player prefix (experimental web player page).

The flag is off by default and the SPA catch-all must never swallow the
reserved routes into index.html: when disabled everything under /player
404s, and when enabled only the built demo page answers.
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
    # V2 will serve authorized shells here; V1 must not answer with anything
    assert client.get("/player/r/abc123").status_code == 404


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
