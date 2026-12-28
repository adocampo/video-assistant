"""Audio-only devices are discovered hidden; the user can show them again."""
import json

from sqlmodel import Session, select

from vass import ha, hadiscover
from vass.db import KV, Player, engine
from vass.players import player_json
from vass.routers.playback import (AudioOnlyIn, PlayerPatch, audio_only_state,
                                   list_players, patch_player, set_audio_only)


def _mp(eid, name, cls=None):
    attrs = {"friendly_name": name, "supported_features": 1}
    if cls:
        attrs["device_class"] = cls
    return {"entity_id": f"media_player.{eid}", "state": "idle",
            "attributes": attrs}


STATES = [
    _mp("hp_echo", "HP Echo", "speaker"),
    # the same screen through two integrations: one of them says «tv»
    _mp("hp_shield", "HP Shield", "speaker"),
    _mp("hp_shield_2", "HP Shield", "tv"),
    _mp("hp_cast", "HP Cast"),
]


async def _sweep(monkeypatch, db, platforms=()):
    async def states(*a):
        return STATES

    async def services(*a):
        return {}

    async def registry(*a):
        return []

    async def entities(*a):
        return [{"entity_id": e, "platform": p} for e, p in platforms]

    monkeypatch.setattr(ha, "ha_url", lambda: "http://ha")
    monkeypatch.setattr(ha, "ha_token", lambda: "t")
    monkeypatch.setattr(ha, "get_states", states)
    monkeypatch.setattr(ha, "get_services", services)
    monkeypatch.setattr(ha, "get_entity_registry", entities)
    monkeypatch.setattr(ha, "get_device_registry", registry)
    await hadiscover.discover(db)


def _mine(db):
    return {p.name: p for p in db.exec(select(Player)).all()
            if p.name.startswith("HP ")}


def _forget(db):
    if row := db.get(KV, hadiscover.AUDIO_ONLY_KEY):
        db.delete(row)
        db.commit()


def _clean(db):
    for p in _mine(db).values():
        db.delete(p)
    db.commit()


async def test_only_audio_only_devices_start_hidden(monkeypatch):
    with Session(engine) as db:
        try:
            await _sweep(monkeypatch, db)
            hidden = {n: player_json(p)["hidden"] for n, p in _mine(db).items()}
            assert hidden == {"HP Echo": True, "HP Shield": False,
                              "HP Cast": False}
        finally:
            _clean(db)


async def test_existing_players_get_the_default_once(monkeypatch):
    with Session(engine) as db:
        try:
            db.add(Player(name="HP Echo", kind="ha", config_json=json.dumps(
                {"media_player_entity": "media_player.hp_echo"})))
            db.commit()
            await _sweep(monkeypatch, db)
            echo = _mine(db)["HP Echo"]
            assert player_json(echo)["hidden"]

            # shown again by the user: later sweeps must respect it
            patch_player(echo.id, PlayerPatch(hidden=False), None, db)
            await _sweep(monkeypatch, db)
            assert not player_json(_mine(db)["HP Echo"])["hidden"]
        finally:
            _clean(db)


async def test_registered_android_tv_remotes_are_hidden_once(monkeypatch):
    remote = [("media_player.hp_cast", "androidtv_remote")]
    with Session(engine) as db:
        try:
            await _sweep(monkeypatch, db)
            await _sweep(monkeypatch, db, remote)
            cast = _mine(db)["HP Cast"]
            assert player_json(cast)["hidden"]

            patch_player(cast.id, PlayerPatch(hidden=False), None, db)
            await _sweep(monkeypatch, db, remote)
            assert not player_json(_mine(db)["HP Cast"])["hidden"]
        finally:
            _clean(db)


async def test_list_leaves_hidden_players_out_unless_asked(monkeypatch):
    with Session(engine) as db:
        try:
            await _sweep(monkeypatch, db)
            visible = {p["name"] for p in await list_players(False, None, db)}
            every = {p["name"] for p in await list_players(True, None, db)}
            assert "HP Echo" not in visible and "HP Echo" in every
            assert "HP Shield" in visible
        finally:
            _clean(db)


async def test_the_user_is_asked_once_and_the_answer_sticks(monkeypatch):
    with Session(engine) as db:
        try:
            _forget(db)
            await _sweep(monkeypatch, db)
            assert audio_only_state(None, db) == {"ask": True, "count": 1,
                                                  "show": False}

            set_audio_only(AudioOnlyIn(show=True), None, db)
            assert not player_json(_mine(db)["HP Echo"])["hidden"]
            assert audio_only_state(None, db) == {"ask": False, "count": 1,
                                                  "show": True}

            # devices found later follow the answer
            _clean(db)
            await _sweep(monkeypatch, db)
            assert not player_json(_mine(db)["HP Echo"])["hidden"]

            set_audio_only(AudioOnlyIn(show=False), None, db)
            assert player_json(_mine(db)["HP Echo"])["hidden"]
            assert not player_json(_mine(db)["HP Shield"])["hidden"]
        finally:
            _clean(db)
            _forget(db)
