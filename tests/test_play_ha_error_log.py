"""A failed launch must leave HA's reason in the server log."""
import logging

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from vass import ha, playback
from vass.db import Player, engine


async def test_launch_failure_is_logged_with_player_and_reason(monkeypatch, caplog):
    async def fake_resolve(*a, **kw):
        return {"url": "http://va/x.ts", "title": "X"}

    async def fail(*a, **kw):
        raise ha.HAError("entity cannot play this")

    monkeypatch.setattr(playback, "resolve", fake_resolve)
    monkeypatch.setattr(playback, "_launch_on_ha", fail)
    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "t")
    with Session(engine) as db:
        p = Player(name="AirPlay box", kind="ha",
                   config_json='{"media_player_entity": "media_player.airplay"}')
        db.add(p)
        db.commit()
        db.refresh(p)
        try:
            with caplog.at_level(logging.WARNING), \
                    pytest.raises(HTTPException) as err:
                await playback.play(db, None, 1, p.id, {"kind": "darr"})
        finally:
            db.delete(p)
            db.commit()
    assert err.value.status_code == 502
    assert "AirPlay box" in caplog.text
    assert "media_player.airplay" in caplog.text
    assert "entity cannot play this" in caplog.text
