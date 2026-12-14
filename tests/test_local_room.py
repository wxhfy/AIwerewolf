from fastapi.testclient import TestClient

from backend.app import app
from backend.application.matches.local_room import issue_invite
from backend.protocols import RoomCreateRequest
from backend.protocols import RoomManager


def test_local_invite_claims_only_one_room_once(monkeypatch):
    with TestClient(app) as owner, TestClient(app) as other:
        room = RoomManager().create_room(RoomCreateRequest())
        path = f"/api/rooms/{room.id}"
        invitation = issue_invite(room.id)
        assert owner.get(path).status_code == 404
        assert other.post("/api/v1/local-view", json={"room": room.id, "ticket": "wrong"}).status_code == 404
        command = {"room": room.id, "ticket": invitation}
        assert owner.post("/api/v1/local-view", json=command).status_code == 200
        assert other.post("/api/v1/local-view", json=command).status_code == 404
        assert owner.get(path).status_code == 200
        assert other.get(path).status_code == 404
        assert issue_invite(room.id) is None
        room2 = RoomManager().create_room(RoomCreateRequest())
        ticket = issue_invite(room2.id)
        monkeypatch.setattr("backend.application.matches.local_room.now", lambda: 9999999999)
        assert other.post("/api/v1/local-view", json={"room": room2.id, "ticket": ticket}).status_code == 404
