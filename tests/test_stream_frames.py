import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from backend.application.matches.timeline import model_table
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import GameSnapshot
from backend.infrastructure.persistence import match_feed
from backend.interfaces.http import match_stream


def snapshot(seq, *, text="你好"):
    return {
        "id": "m",
        "seq": seq,
        "players": [{"id": "a", "seat": 1, "name": "月"}],
        "events": [
            {"day": 1, "phase": "DAY_SPEECH", "type": "CHAT_MESSAGE", "payload": {"actor_id": "a", "speech": text}}
            for _ in range(seq)
        ],
    }


def test_feed_selects_one_projection_and_status_in_one_statement(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/feed.db")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(match_feed, "SessionLocal", sessions)
    with sessions.begin() as db:
        db.add(Game(id="m", status="finished"))
        for i in range(1, 4):
            db.add(GameSnapshot(game_id="m", seq=i, truth_state=snapshot(i, text="private"), public_state=snapshot(i)))
    sql = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, stmt, *args: sql.append(stmt))
    repo = match_feed.MatchFeedRepository()
    status, rows = repo.stream_page("m", after_seq=1, moderator=False, limit=1)
    assert status == "finished" and rows == [snapshot(2)]
    assert len(sql) == 1 and "truth_state" not in sql[0]
    assert repo.latest_snapshot("m") == snapshot(3)
    assert repo.list_snapshots("m", after_seq=2) == [snapshot(3)]
    assert all("truth_state" not in statement for statement in sql)
    sql.clear()
    assert repo.stream_page("m", after_seq=3, moderator=True) == ("finished", [])
    assert repo.stream_page("missing", after_seq=0, moderator=True) == (None, [])
    assert repo.latest_snapshot("m", moderator=True) == snapshot(3, text="private")
    assert all("public_state" not in statement for statement in sql)
    engine.dispose()


def test_delta_is_opt_in_and_reconnects_from_a_full_frame(monkeypatch):
    async def subscribe(match_id):
        return None

    def read(match_id, *, after_seq, moderator):
        return "finished", [snapshot(i) for i in range(after_seq + 1, min(after_seq + 3, 6))]

    monkeypatch.setattr(match_stream.match_notifications, "subscribe", subscribe)
    monkeypatch.setattr(match_stream.repository, "match_status", lambda mid: "finished")
    monkeypatch.setattr(match_stream.repository, "stream_page", read)
    api = FastAPI()
    api.include_router(match_stream.router)
    client = TestClient(api)
    base = "/api/matches/m/stream?table=true"
    for cursor in [0, 2, 4, 5]:
        response = client.get(base + "&delta=true", headers={"Last-Event-ID": str(cursor)})
        events = response.text.strip().split("\n\n")
        assert "event: complete" in events[-1]
        previous = None
        assert len(events) == 6 - cursor
        for seq, item in enumerate(events[:-1], cursor + 1):
            frame = json.loads(item.split("data: ")[1])
            if previous is None:
                assert "event: snapshot" in item
            else:
                assert "event: delta" in item
                assert frame.pop("base_seq") == previous["seq"]
                assert len(frame["events"]) == 1
                frame["events"] = previous["events"] + frame["events"]
            assert frame == model_table(snapshot(seq))
            previous = frame
    assert client.get(base).text.count("event: snapshot") == 5
    assert "event: delta" not in client.get("/api/matches/m/stream?delta=true").text


def test_delta_resets_when_projection_changes():
    frames = [snapshot(1), snapshot(2, text="changed"), snapshot(4), {**snapshot(5), "id": "different"}]
    output, _ = match_stream.encode_page(frames, table=True, delta=True, previous=None)
    assert all(b"event: snapshot" in raw for raw in output)


def test_long_stream_sends_each_visible_turn_once_across_pages():
    """Use payload bytes and event counts instead of wall-clock thresholds in CI."""
    snapshots = [snapshot(i, text="我想听一听三号的理由。") for i in range(1, 129)]
    full, _ = match_stream.encode_page(snapshots, table=True, delta=False, previous=None)
    previous = None
    partial = []
    for offset in (0, 64):
        page, previous = match_stream.encode_page(
            snapshots[offset : offset + 64], table=True, delta=True, previous=previous
        )
        partial.extend(page)

    assert sum(map(len, partial)) < sum(map(len, full)) // 10
    history = []
    for index, (complete, incremental) in enumerate(zip(full, partial, strict=True)):
        frame = json.loads(incremental.split(b"data: ")[1])
        if index:
            assert frame.pop("base_seq") == index
        assert len(frame["events"]) == 1
        history.extend(frame["events"])
        assert {**frame, "events": history} == json.loads(complete.split(b"data: ")[1])
