"""Seerr end-to-end with a fake Seerr: the «request» path the owner asked
to verify against the merged project (mediaId wire, mediaInfo check) AND
against the parents it must still fall back to (tmdbId wire). A tiny real
HTTP server stands in: same routes, so the client is exercised for real,
not mocked at its own function."""
import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from vass import seerr
from vass.routers import series as series_router

_c = itertools.count()

# what the fake answers: set per test
_state = {"routes": {}, "last": None, "bodies": []}


class _FakeSeerr(BaseHTTPRequestHandler):
    def _reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        _state["last"] = {"method": "GET", "path": self.path,
                          "key": self.headers.get("X-Api-Key")}
        r = _state["routes"].get(("GET", self.path.split("?")[0]))
        if r is None:
            self._reply(404, {"message": "not found"})
        else:
            self._reply(*r)

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        _state["last"] = {"method": "POST", "path": self.path,
                          "key": self.headers.get("X-Api-Key"), "body": body}
        _state["bodies"].append(body)
        r = _state["routes"].get(("POST", self.path))
        if r is None:
            self._reply(404, {"message": "not found"})
        else:
            # a callable route inspects the body: the fallback tests need it
            self._reply(*r(body)) if callable(r) else self._reply(*r)

    def log_message(self, *a):    # quiet
        pass


@pytest.fixture()
def fake_seerr(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _FakeSeerr)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(seerr.settings, "current",
                        lambda: {"seerrUrl": base, "seerrApiKey": "k1"})
    _state["routes"], _state["last"], _state["bodies"] = {}, None, []
    yield _state
    srv.shutdown()


class _User:
    id, username = 1, "t"


# --- check: the mediaInfo of the detail (both generations serve it) --------

def test_check_requested_with_season_breakdown(fake_seerr):
    fake_seerr["routes"][("GET", "/api/v1/tv/42")] = (200, {"mediaInfo": {
        "status": 3,
        "requests": [{"id": 9, "status": 2, "requestedBy": {"email": "me@x"},
                      "seasons": [{"seasonNumber": 1, "status": 5},
                                  {"seasonNumber": 2, "status": 3}]}]}})
    r = seerr.check("tv", 42)
    assert r["requested"] and not r["available"] and not r["whole"]
    assert r["seasons"][1]["available"] and not r["seasons"][2]["available"]
    assert r["requestedBy"] == "me"
    assert fake_seerr["last"]["key"] == "k1"      # the API key travels


def test_check_whole_series_request(fake_seerr):
    fake_seerr["routes"][("GET", "/api/v1/tv/7")] = (
        200, {"mediaInfo": {"status": 2, "requests": [{"id": 1, "status": 1,
                                                       "seasons": []}]}})
    r = seerr.check("tv", 7)
    assert r["requested"] and r["whole"]


def test_check_available_without_request(fake_seerr):
    # in the collection but nobody ever requested it here: available, not requested
    fake_seerr["routes"][("GET", "/api/v1/movie/6")] = (
        200, {"mediaInfo": {"status": 5, "requests": []}})
    r = seerr.check("movie", 6)
    assert r["available"] and not r["requested"]


def test_check_declined_is_not_requested(fake_seerr):
    fake_seerr["routes"][("GET", "/api/v1/movie/6")] = (
        200, {"mediaInfo": {"status": 1, "requests": [{"id": 1, "status": 3,
                                                       "seasons": []}]}})
    assert not seerr.check("movie", 6)["requested"]


def test_check_unknown_is_not_requested(fake_seerr):
    assert seerr.check("movie", 999) == {"requested": False}


def test_check_network_error_is_quiet(monkeypatch):
    monkeypatch.setattr(seerr.settings, "current",
                        lambda: {"seerrUrl": "http://127.0.0.1:1",
                                 "seerrApiKey": "k"})
    assert seerr.check("movie", 1) == {"requested": False}


# --- request: new wire first -----------------------------------------------

def test_request_movie_posts_the_seerr_body(fake_seerr):
    fake_seerr["routes"][("POST", "/api/v1/request")] = (201, {"id": 55})
    r = seerr.request("movie", 42)
    assert r == {"ok": True, "requestId": 55}
    assert fake_seerr["last"]["body"] == {"mediaType": "movie", "mediaId": 42}
    assert fake_seerr["last"]["key"] == "k1"


def test_request_series_seasons_are_plain_numbers(fake_seerr):
    fake_seerr["routes"][("POST", "/api/v1/request")] = (201, {"id": 56})
    seerr.request("tv", 42, [2, 3])
    assert fake_seerr["last"]["body"] == {
        "mediaType": "tv", "mediaId": 42, "seasons": [2, 3]}


def test_request_whole_series_sends_the_season_list(fake_seerr):
    # Jellyseerr se plega (500, «reading 'filter'») si se le pide la serie
    # entera sin lista: la lista se lee de su propio detalle y viaja entera
    fake_seerr["routes"][("GET", "/api/v1/tv/42")] = (
        200, {"seasons": [{"seasonNumber": 1}, {"seasonNumber": 2},
                          {"seasonNumber": None}]})   # basura: fuera
    fake_seerr["routes"][("POST", "/api/v1/request")] = (201, {"id": 57})
    r = seerr.request("tv", 42)
    assert r == {"ok": True, "requestId": 57}
    assert fake_seerr["last"]["body"] == {
        "mediaType": "tv", "mediaId": 42, "seasons": [1, 2]}


def test_request_whole_series_without_readable_detail_rides_bare(fake_seerr):
    # si el detalle no se puede leer (Seerr viejo, sin endpoint), se intenta
    # la petición a pelo como siempre: nada nuevo se rompe
    fake_seerr["routes"][("POST", "/api/v1/request")] = (201, {"id": 58})
    seerr.request("tv", 42)
    assert fake_seerr["last"]["body"] == {"mediaType": "tv", "mediaId": 42}


def test_request_falls_back_to_the_parents_body(fake_seerr):
    # an Overseerr that never migrated: it rejects mediaId and wants tmdbId
    def route(body):
        if "mediaId" in body:
            return (400, {"message": "request/body must not have unknown keys"})
        return (201, {"media": {"requestId": 77}})
    fake_seerr["routes"][("POST", "/api/v1/request")] = route
    r = seerr.request("tv", 42, [1])
    assert r == {"ok": True, "requestId": 77}
    assert len(_state["bodies"]) == 2
    assert _state["bodies"][1] == {
        "mediaType": "tv", "tmdbId": 42,
        "seasons": [{"seasonNumber": 1}]}


def test_request_duplicate_is_not_a_failure(fake_seerr):
    fake_seerr["routes"][("POST", "/api/v1/request")] = (
        409, {"message": "Request for this media already exists."})
    assert seerr.request("movie", 42) == {"ok": True, "already": True}


def test_request_error_surfaces_verbatim(fake_seerr):
    fake_seerr["routes"][("POST", "/api/v1/request")] = (
        422, {"message": "Invalid tmdbId", "errors": [{"path": "/x"}]})
    with pytest.raises(RuntimeError, match="Seerr 422: Invalid tmdbId"):
        seerr.request("movie", 42)


def test_request_network_error_names_the_class(fake_seerr, monkeypatch):
    monkeypatch.setattr(seerr.settings, "current",
                        lambda: {"seerrUrl": "http://127.0.0.1:1",
                                 "seerrApiKey": "k"})
    with pytest.raises(RuntimeError, match="Seerr not responding"):
        seerr.request("movie", 42)


# --- the endpoints the SPA calls --------------------------------------------

def test_endpoint_request_roundtrip(fake_seerr):
    fake_seerr["routes"][("POST", "/api/v1/request")] = (201, {"id": 61})
    r = series_router.seerr_request(
        series_router.SeerrReqIn(kind="movie", tmdb_id=6), _User())
    assert r["ok"] and r["requestId"] == 61


def test_endpoint_status_roundtrip(fake_seerr):
    fake_seerr["routes"][("GET", "/api/v1/movie/6")] = (
        200, {"mediaInfo": {"status": 2, "requests": [{"id": 1, "status": 1,
                                                       "seasons": []}]}})
    r = series_router.seerr_status(kind="movie", tmdb_id=6, user=_User())
    assert r["configured"] and r["requested"]


def test_endpoint_without_config_says_where(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(seerr.settings, "current",
                        lambda: {"seerrUrl": "", "seerrApiKey": ""})
    with pytest.raises(HTTPException) as e:
        series_router.seerr_request(
            series_router.SeerrReqIn(kind="movie", tmdb_id=6), _User())
    # the 400 must name the place, not just fail: the view shows it verbatim
    assert e.value.status_code == 400 and "Settings" in e.value.detail
    # and the status endpoint stays honest about not being configured
    assert series_router.seerr_status(kind="movie", tmdb_id=6,
                                      user=_User()) == {"configured": False}
