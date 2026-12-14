"""快速桌的真人视角、操作与事件恢复。"""

import json

import pytest
from fastapi.testclient import TestClient

from backend.app import app

ROOT = "/api/v1/tables"


def read_table(client, path):
    response = client.get(path + "/stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return json.loads(response.text.split("data: ", 1)[1])


def test_seer_visibility_and_turn_replay():
    with TestClient(app) as client:
        created = client.post(ROOT, json={"mode": "play", "count": 9, "role": "Seer"})
        assert created.status_code == 201
        path = ROOT + "/" + created.json()["id"]
        assert TestClient(app).get(path + "/stream").status_code == 404
        table = read_table(client, path)
        assert table["prompt"]["kind"] == "DIVINE"
        assert [p["role"] for p in table["players"] if p.get("role")] == ["Seer"]
        assert "seed" not in table
        assert not any(e.get("private") for e in table["events"])
        url = path + "/moves"
        assert client.post(url, json={"revision": 0, "option": "skip"}).status_code == 422
        assert read_table(client, path) == table
        choices = table["prompt"]["options"]
        move = {"revision": 0, "option": choices[0]["id"]}
        assert client.post(url, json=move).status_code == 200
        after = read_table(client, path)
        assert after["revision"] == 1
        assert any(e["kind"] == "check" and e["target"] == choices[0]["target"] for e in after["events"])
        assert after["events"][: len(table["events"])] == table["events"]
        assert client.post(url, json=move).status_code == 200
        assert client.post(url, json={**move, "option": choices[1]["id"]}).status_code == 409
        assert read_table(client, path) == after


@pytest.mark.parametrize("mode,role", [("watch", None), ("play", "Werewolf"), ("play", "Witch")])
def test_play_to_end(mode, role):
    with TestClient(app) as client:
        created = client.post(ROOT, json={"mode": mode, "count": 9, "role": role})
        assert created.status_code == 201
        path = ROOT + "/" + created.json()["id"]
        for revision in range(70):
            table = read_table(client, path)
            assert table["revision"] == revision
            assert [e["seq"] for e in table["events"]] == list(range(1, len(table["events"]) + 1))
            if table["winner"]:
                assert table["prompt"] is None
                assert table["events"][-1]["kind"] == "end"
                assert all(p.get("role") for p in table["players"])
                return
            prompt = table["prompt"]
            if mode == "watch":
                assert prompt["kind"] == "CONTINUE"
            if revision == 0 and role == "Werewolf":
                pack = {p["seat"] for p in table["players"] if p.get("role")}
                assert len(pack) == 3
                assert all(o["target"] not in pack for o in prompt["options"])
            choice = prompt["options"][0]
            move = {"revision": revision, "option": choice["id"]}
            if choice["type"] == "talk":
                move["speech"] = f"第{revision}次发言，我怀疑3号"
            assert client.post(path + "/moves", json=move).status_code == 200
        pytest.fail("对局未正常结束")


def test_drama_is_deterministic_across_turns_and_signup():
    from backend.application.matches.quick import QuickTable

    moves = []
    speeches = []
    for step in range(65):
        table = QuickTable(22, 9, "play", "Seer", moves).play_turn()
        if table["winner"]:
            break
        prompt = table["prompt"]
        opt = next((o for o in prompt["options"] if o["id"] == "join"), prompt["options"][0])
        move = {"option": opt["id"]}
        if move["option"] == "talk":
            move["speech"] = f"我怀疑3号，轮次{step}。"
            speeches.append(move["speech"])
        moves.append(move)
    assert table["winner"] and speeches
    assert [e["text"] for e in table["events"] if e["actor"] == 1 and e["kind"] == "speech"] == speeches
    assert QuickTable(22, 9, "play", "Seer", moves).play_turn() == table


def test_variants_and_action_limits():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.quick import QuickTable

    with pytest.raises(IllegalMove):
        QuickTable(27, 9, "play", "Guard", [])
    with pytest.raises(IllegalMove):
        QuickTable(27, 9, "play", "Werewolf", [{"option": "attack:1"}]).play_turn()
    for role in ("Witch", "Guard", "WhiteWolfKing", "Hunter", "Idiot", "Villager"):
        t = QuickTable(19, 12, "play", role, []).play_turn()
        assert t["players"][0]["role"] == role
        assert not any(o["type"] == "witch_save_and_poison" for o in t["prompt"]["options"])
        if role == "Guard":
            assert any(o["target"] == 1 for o in t["prompt"]["options"])


def test_watch_speakers_do_not_echo_same_lines_or_double_claim():
    import re

    from backend.application.matches.quick import QuickTable

    for seed in range(20):
        game = QuickTable(seed, 12, "watch", None, [])
        game._select = lambda kind, options: (options[0], "")
        table = game.play_turn()
        wolves = {p["seat"] for p in table["players"] if p["role"] in ("Werewolf", "WhiteWolfKing")}
        seen, fake_seers = set(), set()
        for event in table["events"]:
            if event["kind"] != "speech":
                continue
            text = event["text"]
            if "我跳预言家" in text and event["actor"] in wolves:
                fake_seers.add(event["actor"])
            signature = event["day"], re.sub(r"\d+", "#", text)
            assert signature not in seen
            seen.add(signature)
        assert len(fake_seers) <= 1


def test_journal_survives_localized_system_messages():
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import EventType

    game = QuickTable(17, 9, "watch", None, [])
    table = game.play_turn()
    assert any(e["kind"] == "badge" for e in table["events"])
    for event in game.state.events:
        if event.type == EventType.SYSTEM_MESSAGE:
            event.payload["message"] = "系统提示"
    assert game._timeline() == table["events"]
