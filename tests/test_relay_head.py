"""HA probes the live TV relay with HEAD before playing."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from vass.db import Source, engine
from vass.routers.playback import router


def test_head_answers_without_opening_the_channel():
    app = FastAPI()
    app.include_router(router)
    with Session(engine) as db:
        s = Source(name="head", kind="dispatcharr",
                   config_json='{"url": "http://127.0.0.1:1", "token": "t"}')
        db.add(s)
        db.commit()
        db.refresh(s)
        try:
            client = TestClient(app)
            for query in ("", "?aa=1"):
                r = client.head(f"/play/darr/{s.id}/abc{query}")
                assert r.status_code == 200
                assert r.headers["content-type"] == "video/mp2t"
                assert "content-length" not in r.headers
            assert client.head("/play/darr/999999/abc").status_code == 404
        finally:
            db.delete(s)
            db.commit()
