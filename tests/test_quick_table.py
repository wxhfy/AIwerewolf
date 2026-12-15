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
    assert [
        e["text"] for e in table["events"] if e["actor"] == 1 and e["kind"] == "speech" and not e.get("hearing")
    ] == speeches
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


def test_local_votes_honor_final_call_and_respect_runoff_targets():
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = QuickTable(5, 9, "watch", None, [])
    voter = next(p for p in game.state.players if p.role == Role.VILLAGER)
    others = [p for p in game.state.players if p.id != voter.id]
    game.state.day = 1
    game.state.phase = Phase.DAY_SPEECH
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": voter.id, "speech": f"我先投{others[0].seat}号。"})
    game.state.phase = Phase.DAY_SHERIFF_CLOSING
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": voter.id, "speech": f"我来归票{others[1].seat}号。"})
    game.state.phase = Phase.DAY_VOTE
    assert {game._ask(voter, "VOTE").target_id for _ in range(10)} == {others[1].id}
    game.state.pk_targets = [others[2].id, others[3].id]
    assert game._ask(voter, "VOTE").target_id in game.state.pk_targets


def test_negated_vote_and_past_vote_are_not_new_accusations():
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    def choices(speech):
        game = QuickTable(12, 9, "watch", None, [])
        game.state.day = 2
        game.state.phase = Phase.DAY_SPEECH
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": "1", "speech": speech})
        game.state.phase = Phase.DAY_VOTE
        voter = next(p for p in game.state.players if p.role == Role.VILLAGER and p.id not in {"1", "3"})
        return [game._ask(voter, "VOTE").target_id for _ in range(15)]

    neutral = choices("我再听听。")
    assert choices("我不投 3 号。想听 5 号聊聊投4号的事。") == neutral
    assert choices("我怀疑 3 号。") != neutral
    assert choices("我是预言家，没有查杀3号。") == choices("我是预言家。")
    assert choices("我是预言家，查杀 3 号。") == choices("我是预言家，查杀3号。")


def test_village_uses_only_public_idiot_reveal():
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = QuickTable(9, 12, "watch", None, [])
    idiot = next(p for p in game.state.players if p.role == Role.IDIOT)
    seer = next(p for p in game.state.players if p.role == Role.SEER)
    game.state.day = 1
    game.state.phase = Phase.DAY_SPEECH
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": idiot.id, "speech": "我是预言家。"})
    game.state.phase = Phase.NIGHT_SEER_ACTION
    assert game._ask(seer, "DIVINE").target_id == idiot.id
    game.state.phase = Phase.DAY_RESOLVE
    game._log(EventType.SYSTEM_MESSAGE, "public", {"notice": "idiot", "player_id": idiot.id})
    game.state.day = 2
    game.state.phase = Phase.NIGHT_SEER_ACTION
    assert game._ask(seer, "DIVINE").target_id != idiot.id


def test_white_wolf_prioritizes_enemy_claim_over_pack_claim():
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import Alignment
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = QuickTable(19, 12, "watch", None, [])
    king = next(p for p in game.state.players if p.role == Role.WHITE_WOLF_KING)
    ally = next(p for p in game.state.players if p.role == Role.WEREWOLF)
    rival = next(p for p in game.state.players if p.alignment == Alignment.VILLAGE)
    game.state.day = 1
    game.state.phase = Phase.DAY_SPEECH
    for speaker in (ally, rival):
        game._log(
            EventType.CHAT_MESSAGE, "public", {"actor_id": speaker.id, "speech": f"我是预言家，查杀{king.seat}号。"}
        )
    targets = [game._ask(king, "BOOM").target_id for _ in range(20)]
    assert {t for t in targets if t} == {rival.id}
    assert None in targets


@pytest.mark.parametrize(
    ("version", "digest"),
    [
        (None, "e8ba545381a965fdd5a2b9c6db0003351eb964c18c69f119589c1a5afcf9e0ec"),
        (2, "144201afd09822d53144686fcec477e36de916ad76550158f8a561051bcc35b8"),
    ],
)
def test_previous_table_replays_pre_upgrade_actions(version, digest):
    import hashlib

    from backend.application.matches.table_service import _run

    setup = {"seed": 0, "count": 9, "mode": "watch", "role": None}
    if version:
        setup["bot_version"] = version
    moves = []
    for _ in range(10):
        table = _run(setup, moves)
        if table["winner"]:
            break
        moves.append({"option": table["prompt"]["options"][0]["id"]})
    # Frozen before the first strategy upgrade and before public questions, respectively.
    assert hashlib.sha256(json.dumps(table["events"], sort_keys=True).encode()).hexdigest() == digest
