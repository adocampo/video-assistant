"""Google Cast: pick the entity that can play video."""
import json

from sqlmodel import Session, select

from vass import ha, hadiscover
from vass.db import Player, engine


def _mp(eid, name, state="idle", features=1):
    return {"entity_id": f"media_player.{eid}", "state": state,
            "attributes": {"friendly_name": name,
                           "supported_features": features}}


async def test_discovery_prefers_cast_and_repoints_old_players(monkeypatch):
    states = [_mp("cv_box", "CV Box"),
              _mp("cv_box_ma", "CV Box", features=999),
              _mp("cv_remote", "CV Remote", features=999)]
    platforms = {"cv_box": "cast", "cv_box_ma": "music_assistant",
                 "cv_remote": "androidtv_remote"}

    async def get_states(*a):
        return states

    async def services(*a):
        return {}

    async def registry(*a):
        return [{"entity_id": f"media_player.{k}", "platform": v}
                for k, v in platforms.items()]

    async def devices(*a):
        return []

    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "t")
    monkeypatch.setattr(ha, "get_states", get_states)
    monkeypatch.setattr(ha, "get_services", services)
    monkeypatch.setattr(ha, "get_entity_registry", registry)
    monkeypatch.setattr(ha, "get_device_registry", devices)

    def mine(db):
        return {p.name: json.loads(p.config_json)
                for p in db.exec(select(Player)).all()
                if p.name.startswith("CV ")}

    with Session(engine) as db:
        try:
            db.add(Player(name="CV Box", kind="ha", config_json=json.dumps(
                {"media_player_entity": "media_player.cv_box_ma"})))
            db.commit()
            await hadiscover.discover(db)
            found = mine(db)
            assert found["CV Box"]["media_player_entity"] == "media_player.cv_box"
            assert found["CV Box"]["cast"] is True
            assert "CV Remote" not in found      # it can't be sent a URL
        finally:
            for p in db.exec(select(Player)).all():
                if p.name.startswith("CV "):
                    db.delete(p)
            db.commit()
