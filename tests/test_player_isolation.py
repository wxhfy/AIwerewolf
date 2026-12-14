"""Browser and account isolation for the model room and its downstream game."""

from fastapi.testclient import TestClient

from backend.app import app
from backend.db.database import SessionLocal
from backend.db.models import GameRoom
from backend.db.models import MatchCommand
from backend.db.models import MatchJob


def test_separate_players_keep_their_own_rooms_and_games():
    with TestClient(app) as first, TestClient(app) as second:
        room = first.post("/api/rooms?player_count=7").raise_for_status().json()["id"]
        mid = first.post(f"/api/rooms/{room}/prepare").raise_for_status().json()["id"]
        rival = second.post("/api/rooms?player_count=7").raise_for_status().json()["id"]
        assert [r["id"] for r in first.get("/api/rooms").json()] == [room]
        assert [r["id"] for r in second.get("/api/rooms").json()] == [rival]
        for path in ("/api/history", "/api/games"):
            assert [g["id"] for g in first.get(path).json()] == [mid]
            assert second.get(path).json() == []
        assert first.get(f"/api/rooms/{room}/snapshot").status_code == 200
        assert first.get(f"/api/v1/matches/{mid}").status_code == 200
        for path in (
            f"/api/rooms/{room}",
            f"/api/rooms/{room}/snapshot?show_private=true",
            f"/api/rooms/{room}/games",
            f"/api/rooms/{room}/control-status",
            f"/api/history/{mid}",
            f"/api/matches/{mid}",
            f"/api/matches/{mid}/events",
            f"/api/matches/{mid}/stream?table=true",
            f"/api/games/{mid}",
            f"/api/games/{mid}/metrics",
            f"/api/games/{mid}/runtime_metrics",
            f"/api/games/{mid}/reviews",
            f"/api/games/{mid}/reviews/status",
            f"/api/games/{mid}/reviews/html",
            f"/api/games/{mid}/reviews.md",
            f"/api/replay/{mid}",
            f"/api/replay/{mid}.json",
            f"/api/v1/matches/{mid}",
            f"/api/v1/matches/{mid}/analysis",
            f"/api/v1/matches/{mid}/decisions",
            f"/api/v1/matches/{mid}/decision-evaluations",
        ):
            assert second.get(path).status_code == 404, path
        for path in (
            f"/api/rooms/{room}/prepare",
            f"/api/rooms/{room}/start",
            f"/api/rooms/{room}/pause",
            f"/api/rooms/{room}/resume",
            f"/api/v1/matches/{mid}/analysis/retry",
            f"/api/strategy/knowledge/extract/{mid}",
        ):
            assert second.post(path).status_code == 404, path
        commands = f"/api/v1/matches/{mid}/commands"
        command = {"command_id": f"pause-{mid}", "type": "pause", "payload": {}}
        assert second.post(commands, json=command).status_code == 404
        with SessionLocal() as db:
            job = db.query(MatchJob).filter_by(game_id=mid).one()
            assert job.status == "prepared" and job.control_state == "running"
            assert not db.query(MatchCommand).filter_by(id=command["command_id"]).count()
        assert first.post(commands, json=command).status_code == 200
        with SessionLocal() as db:
            row = db.query(MatchCommand).filter_by(id=command["command_id"]).one()
            assert row.actor_id == db.get(GameRoom, room).owner_id
            assert row.actor_id != "anonymous"


def test_browser_identity_is_stable_and_old_unowned_rooms_are_not_claimed():
    from backend.protocols import RoomCreateRequest
    from backend.protocols import RoomManager

    with TestClient(app) as first, TestClient(app) as second:
        old_room = RoomManager().create_room(RoomCreateRequest())
        me = first.get("/api/v1/me").raise_for_status().json()
        assert me["user_id"] and first.get("/api/v1/me").json() == me
        assert second.get("/api/v1/me").json()["user_id"] != me["user_id"]
        assert first.get(f"/api/rooms/{old_room.id}").status_code == 404
        assert second.get(f"/api/rooms/{old_room.id}").status_code == 404
        assert first.get("/api/rooms").json() == []
        assert second.get("/api/rooms").json() == []


def test_authenticated_player_identity_follows_account_across_devices(monkeypatch):
    import secrets

    one, two = secrets.token_urlsafe(), secrets.token_urlsafe()
    monkeypatch.setenv("AUTH_MODE", "static_token")
    monkeypatch.setenv("AUTH_TOKENS", f"{one}|account-one|player,{two}|account-two|player")
    with TestClient(app) as first, TestClient(app) as second:
        first.headers["Authorization"] = f"Bearer {one}"
        room_id = first.post("/api/rooms", json={"owner_id": "account-two"}).raise_for_status().json()["id"]
        assert first.get("/api/v1/me").json()["user_id"] == "account-one"
        assert second.get("/api/rooms").status_code == 401
        second.headers["Authorization"] = f"Bearer {two}"
        assert second.get(f"/api/rooms/{room_id}").status_code == 404
        second.headers["Authorization"] = f"Bearer {one}"
        assert second.get(f"/api/rooms/{room_id}").status_code == 200


def test_existing_rooms_gain_nullable_ownership_and_index_without_reassignment():
    from sqlalchemy import create_engine
    from sqlalchemy import inspect

    from backend.db.database import _ensure_compatibility_schema

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE rooms (id VARCHAR PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO rooms VALUES ('historic-room')")
        _ensure_compatibility_schema(conn)
        _ensure_compatibility_schema(conn)
        assert conn.exec_driver_sql("SELECT id, owner_id FROM rooms").one() == ("historic-room", None)
        assert any(i["column_names"] == ["owner_id"] for i in inspect(conn).get_indexes("rooms"))
    engine.dispose()
