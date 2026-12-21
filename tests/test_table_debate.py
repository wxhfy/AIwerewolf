"""Public questioning is one replayable move, never an extra vote or a private peek."""

import pytest

from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable


def discussion(version=3):
    moves = []
    for _ in range(8):
        table = QuickTable(0, 9, "play", "Villager", moves, bot_version=version).play_turn()
        if table["prompt"]["kind"] == "TALK":
            return table, moves
        moves.append({"option": table["prompt"]["options"][0]["id"]})
    pytest.fail("No daytime speech")


@pytest.mark.parametrize("question", [{"option": "ask:3"}, {"option": "talk", "speech": "３号，你今天打算投谁？"}])
def test_daytime_question_gets_one_public_answer_and_keeps_the_floor(question):
    table, moves = discussion()
    assert "ask:3" in {o["id"] for o in table["prompt"]["options"]}

    def play(*extra):
        return QuickTable(0, 9, "play", "Villager", [*moves, question, *extra], bot_version=3).play_turn()

    answered = play()
    assert answered == play()
    assert answered["events"][:-2] == table["events"]
    ask, reply = answered["events"][-2:]
    assert ask["actor"] == 1 and reply["actor"] == 3
    assert not ask["private"] and not reply["private"]
    assert reply["pledge"] not in (None, 3)
    assert f"投{reply['pledge']}号" in reply["text"]
    assert answered["prompt"]["kind"] == "TALK"
    assert [o["id"] for o in answered["prompt"]["options"]] == ["talk"]
    with pytest.raises(IllegalMove):
        play({"option": "ask:4"})
    assert not any(p.get("role") for p in answered["players"][1:])


def test_old_games_and_non_questions_keep_normal_turn_order():
    old, moves = discussion(2)
    assert all(o["type"] != "ask" for o in old["prompt"]["options"])
    with pytest.raises(IllegalMove):
        QuickTable(0, 9, "play", "Villager", [*moves, {"option": "ask:3"}], bot_version=2).play_turn()
    _, moves = discussion()
    for line in ("我不投 3 号。", "听说 3 号今天投谁？", "1号，你投谁？", "我怀疑3号。"):
        table = QuickTable(
            0, 9, "play", "Villager", [*moves, {"option": "talk", "speech": line}], bot_version=3
        ).play_turn()
        assert not any("pledge" in e for e in table["events"])
        assert table["prompt"]["kind"] != "TALK"


def test_speaking_up_can_save_a_seat_and_vouching_for_a_wolf_costs_trust():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    def choices(speech, reveal=False):
        game = QuickTable(0, 9, "watch", None, [], bot_version=3)
        game.state.day = 1
        game.state.phase = Phase.DAY_SPEECH
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": "1", "speech": speech})
        if reveal:
            game.state.phase = Phase.DAY_RESOLVE
            game._log(EventType.PLAYER_DIED, "public", {"player_id": "3", "revealed_camp": "wolf"})
            game.state.player("3").alive = False
            game.state.day = 2
        game.state.phase = Phase.DAY_VOTE
        voter = next(p for p in game.state.players if p.role == Role.VILLAGER and p.id not in {"1", "3"})
        return [game._ask(voter, "VOTE").target_id for _ in range(50)]

    neutral = choices("过。")
    assert choices("我不保3号。") == neutral
    assert choices("我保3号。").count("3") < neutral.count("3")
    assert choices("我保3号。", True).count("1") > choices("过。", True).count("1")


def test_daytime_answer_never_uses_someone_elses_private_result():
    from backend.engine.models import EventType

    _, moves = discussion()
    results = []
    for is_wolf in (False, True):
        game = QuickTable(0, 9, "play", "Villager", [*moves, {"option": "ask:3"}], bot_version=3)
        game._log(
            EventType.PRIVATE_INFO,
            "private",
            {"kind": "seer_result", "target_id": "5", "is_wolf": is_wolf},
            visible_to=["1"],
        )
        results.append(game.play_turn()["events"][-1])
    assert results[0] == results[1]


def test_human_vote_switch_is_challenged_without_confusing_the_runoff():
    _, moves = discussion()
    moves += [
        {"option": "ask:3"},
        {"option": "talk", "speech": "我投３号。"},
        {"option": "vote:4"},
        {"option": "vote:2"},
        {"option": "next"},
    ]
    events = QuickTable(0, 9, "play", "Villager", moves, bot_version=3).play_turn()["events"]
    votes = [(e["text"], e["target"]) for e in events if e["phase"] == "DAY_VOTE" and e["actor"] == 1]
    assert votes == [("放逐", 4), ("加赛", 2)]
    assert any("1号，你说投3号，最后却投了4号" in e["text"] for e in events if e["day"] == 2)


def test_question_survives_lost_acknowledgement_and_rejects_another_target(monkeypatch):
    import json

    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches import table_service

    monkeypatch.setattr(table_service.secrets, "randbits", lambda bits: 0)
    root = "/api/v1/tables"
    with TestClient(app) as client:
        created = client.post(root, json={"mode": "play", "count": 9, "role": "Villager"})
        assert created.status_code == 201
        path = root + "/" + created.json()["id"]

        def snapshot():
            return json.loads(client.get(path + "/stream").text.split("data: ", 1)[1])

        def submit(revision, option):
            return client.post(path + "/moves", json={"revision": revision, "option": option}).status_code

        _, moves = discussion()
        for revision, move in enumerate(moves):
            assert submit(revision, move["option"]) == 200
        before = snapshot()
        rev = before["revision"]
        assert submit(rev, "ask:3") == 200
        assert submit(rev, "ask:3") == 200
        assert submit(rev, "ask:4") == 409
        assert submit(rev + 1, "ask:4") == 422
        after = snapshot()
        assert after["revision"] == rev + 1
        assert after["events"][:-2] == before["events"]
        assert after["events"][-1]["actor"] == 3
        expected = QuickTable(0, 9, "play", "Villager", [*moves, {"option": "ask:3"}]).play_turn()
        assert after["events"][-1]["pledge"] == expected["events"][-1]["pledge"] == 2
        assert after["prompt"]["kind"] == "TALK"
        assert not any(e["private"] for e in after["events"])


def test_a_villager_challenges_the_person_who_falsely_claimed_to_check_them():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = QuickTable(1, 9, "watch", None, [], bot_version=3)
    me = next(p for p in game.state.players if p.role == Role.VILLAGER)
    liar, rival = [p for p in game.state.players if p.id != me.id][:2]
    game.state.day = 1
    game.state.phase = Phase.DAY_SPEECH
    for actor, line in [(liar, f"我跳预言家，查杀{me.seat}号。"), (rival, "我是预言家。")]:
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": actor.id, "speech": line})
    reply = game._ask(me, "TALK")
    assert f"{liar.seat}号" in reply.speech and "查杀" in reply.speech
    game.state.phase = Phase.DAY_VOTE
    assert game._ask(me, "VOTE").target_id == liar.id


def test_sheriff_does_not_reward_a_disproved_accuser_but_old_game_keeps_its_badge():
    moves = [
        {"option": "attack:2"},
        {"option": "stay"},
        {"option": "vote:3"},
        {"option": "ask:3"},
        {"option": "talk", "speech": "我跳预言家，查杀3号。"},
        {"option": "vote:3"},
    ]

    def transfer(version):
        table = QuickTable(6, 9, "play", "Werewolf", moves, bot_version=version).play_turn()
        assert any(e["actor"] == 3 and e.get("pledge") == 7 for e in table["events"])
        assert any(e["actor"] == 3 and e["text"] == "放逐" and e["target"] == 1 for e in table["events"])
        return next(e["target"] for e in table["events"] if e["kind"] == "badge" and e["actor"] == 3)

    assert transfer(3) == 1
    assert transfer(4) not in (1, 3)


def test_seer_passes_badge_to_own_good_check_even_if_another_seat_claims_seer():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = QuickTable(1, 9, "watch", None, [], bot_version=4)
    me = next(p for p in game.state.players if p.role == Role.SEER)
    liar, good = [p for p in game.state.players if p.id != me.id][:2]
    game.state.day = 1
    game.state.phase = Phase.NIGHT_SEER_ACTION
    game._log(
        EventType.PRIVATE_INFO,
        "private",
        {"kind": "seer_result", "target_id": good.id, "is_wolf": False},
        visible_to=[me.id],
    )
    game.state.phase = Phase.DAY_SPEECH
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": liar.id, "speech": "我是预言家。"})
    game.state.phase = Phase.BADGE_TRANSFER
    me.alive = False
    assert game._ask(me, "TRANSFER_BADGE").target_id == good.id


def test_guard_reconsiders_a_claim_only_after_a_public_flip():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    def choices(revealed):
        game = QuickTable(2, 10, "watch", None, [], bot_version=4)
        guard = next(p for p in game.state.players if p.role == Role.GUARD)
        liar, victim = [p for p in game.state.players if p.id != guard.id][:2]
        game.state.day = 1
        game.state.phase = Phase.DAY_SPEECH
        game._log(
            EventType.CHAT_MESSAGE,
            "public",
            {"actor_id": liar.id, "speech": f"我是预言家，查杀{victim.seat}号。"},
        )
        game.state.phase = Phase.DAY_RESOLVE
        data = {"player_id": victim.id}
        if revealed:
            data["revealed_camp"] = "village"
        game._log(EventType.PLAYER_DIED, "public", data)
        victim.alive = False
        game.state.day = 2
        game.state.phase = Phase.NIGHT_GUARD_ACTION
        return {game._ask(guard, "GUARD").target_id == liar.id for _ in range(8)}

    assert choices(False) == {True}
    assert choices(True) == {False}
