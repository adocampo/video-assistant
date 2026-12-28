"""Google Cast: pick the entity that can play video, and hand it HLS."""
import json

import pytest
from sqlmodel import Session, select

from vass import casthls, ha, hadiscover, playback
from vass.db import KV, Player, engine


@pytest.mark.parametrize("url,expected", [
    ("http://va/play/darr/1/abc?aa=1", True),
    ("http://va/files/x?stream=va&fmt=ts", True),
    ("http://va/transcode?src=x", True),
    ("http://va/transcode?src=x&fmt=mp4", False),
    ("http://va/play/darrvod/1/movie/u", False),
    ("http://va/play/darrvod/1/movie/u?sindex=0&vh=540", True),
    ("http://va/files/x.mp4", False),
])
def test_only_mpegts_urls_are_wrapped(url, expected):
    assert casthls.needs_wrap(url) is expected


async def test_cast_player_gets_hls_with_the_segment_hint(monkeypatch):
    calls = []

    async def call_service(url, token, domain, service, data):
        calls.append(data)

    async def alive(*a):
        return None

    monkeypatch.setattr(ha, "call_service", call_service)
    monkeypatch.setattr(playback, "_alive_check", alive)
    monkeypatch.setattr(casthls, "wrap",
                        lambda u: "http://va/play/hls/s/index.m3u8")
    p = Player(name="tv", kind="ha", config_json=json.dumps(
        {"media_player_entity": "media_player.tv", "cast": True}))
    await playback._launch_on_ha(p, "http://va/play/darr/1/abc", "News")
    data = calls[0]
    assert data["media_content_id"].endswith("index.m3u8")
    assert data["media_content_type"] == "application/vnd.apple.mpegurl"
    assert data["extra"]["stream_type"] == "LIVE"
    assert data["extra"]["media_info"]["hlsSegmentFormat"] == "ts"
    assert data["extra"]["title"] == "News"
    assert "metadata" not in data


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
