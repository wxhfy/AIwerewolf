"""Quick roleplay is replayed from confirmed moves, with a separate private pack channel."""

import pytest

from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable


def run(*moves, role="Werewolf", seed=6, version=5):
    actions = [{"option": m} if isinstance(m, str) else {"option": m[0], "speech": m[1]} for m in moves]
    return QuickTable(seed, 9, "play", role, actions, bot_version=version).play_turn()


def ids(table):
    return [o["id"] for o in table["prompt"]["options"]]


def test_discuss_then_commit_attack_and_follow_the_assigned_claim():
    start = run()
    assert {"plot:2", "bluff:6:3", "cover:1"} <= set(ids(start))
    assert "plot:6" not in ids(start)
    assert "bluff:2:3" not in ids(start)
    plan = ["plot:2", "bluff:6:3"]
    agreed = run(*plan)
    exchanges = [e for e in agreed["events"] if e["kind"] == "whisper"]
    assert len(exchanges) >= 4 and all(e["private"] for e in exchanges)
    assert {e["actor"] for e in exchanges} == {1, 6, 9}
    assert not any(e["text"] == "提议夜袭" for e in agreed["events"])
    assert all(i.startswith("attack:") for i in ids(agreed))
    assert agreed == run(*plan)
    with pytest.raises(IllegalMove):
        run(*plan, "cover:6")
    with pytest.raises(IllegalMove):
        run("bluff:2:3")
    day = run(*plan, "attack:2", "stay", "vote:5", ("talk", "过。"))
    assert day["events"][: len(agreed["events"])] == agreed["events"]
    assert any(e["text"] == "狼队决定夜袭" and e["target"] == 2 for e in day["events"])
    assert any(e["actor"] == 6 and "我跳预言家" in e["text"] and "查杀3号" in e["text"] for e in day["events"])
    assert not any(e["actor"] == 9 and "我跳预言家" in e["text"] for e in day["events"])


def test_cover_changes_daytime_speech_without_leaking_the_plan():
    day = run("cover:1", "attack:2", "stay", "vote:3", ("talk", "过。"))
    assert any(e["actor"] in {6, 9} and "我保1号" in e["text"] for e in day["events"] if not e["private"])
    assert all("狼队密议" not in e["text"] for e in day["events"] if not e["private"])


def test_village_never_receives_private_plans_even_at_end():
    for mode in ("play", "watch"):
        moves = []
        for _ in range(60):
            table = QuickTable(6, 9, mode, "Villager" if mode == "play" else None, moves, bot_version=5).play_turn()
            if table["winner"]:
                break
            o = table["prompt"]["options"][0]
            assert o["type"] not in {"plot", "bluff", "cover"}
            moves.append({"option": o["id"], "speech": "过。" if o["type"] == "talk" else ""})
        assert table["winner"]
        whispers = [e for e in table["events"] if e["kind"] == "whisper"]
        assert bool(whispers) == (mode == "watch")
        assert all(e["private"] for e in whispers)
        if mode == "play":
            assert not any(e["private"] for e in table["events"])


def test_public_personalities_are_tied_to_faces_not_hidden_roles():
    a, b = run(), run(seed=31, role="Seer")
    assert [p.get("style") for p in a["players"]] == [p.get("style") for p in b["players"]]
    assert len({p["style"] for p in a["players"][1:]}) >= 6
    assert "style" not in a["players"][0]
    assert not any(p.get("style") for p in run(version=4)["players"])


def test_followups_keep_the_original_call_and_return_the_floor():
    moves = ["stay", "vote:5", "ask:3"]

    def play(*extra):
        return run(*moves, *extra, role="Villager", seed=0)

    first = play()
    assert "press:3" in ids(first) and "press:4" in ids(first)
    pledged = first["events"][-1]["pledge"]
    why = ("press:3", "你为什么盯着他？有什么证据？")
    reply = play(why)
    assert reply["events"][:-2] == first["events"]
    assert reply["events"][-1]["actor"] == 3
    assert f"{pledged}号" in reply["events"][-1]["text"]
    second = ("press:4", "你同意三号的判断吗？")
    more = play(why, second)
    assert more["events"][-1]["actor"] == 4 and "3号" in more["events"][-1]["text"]
    assert len([e for e in more["events"] if e.get("pledge")]) == 1
    assert ids(more) == ["talk"]
    with pytest.raises(IllegalMove):
        play(why, second, why)
    with pytest.raises(IllegalMove):
        play(("press:1", "自问自答？"))
    assert play(why, second, ("talk", "我保3号。"))["prompt"]["kind"] == "VOTE"
    assert all("press:" not in i for i in ids(run(*moves, role="Villager", seed=0, version=4)))


def test_persuasion_tracks_old_and_new_position_and_rejects_false_quotes():
    def village(*steps):
        return run("stay", "vote:3", "ask:5", *steps, role="Villager", seed=1)

    assert village()["events"][-1]["pledge"] == 2
    original = village(("press:5", "别投４号。"))
    assert original["events"][-1]["retort"] == 2
    change = ("press:5", "别投二号，改投４号。")
    quote = ("press:5", "你刚才不是说投七号吗？")
    response = village(change, quote)["events"][-1]
    assert response["retort"] == 4
    assert "2号" in response["text"] and "4号" in response["text"] and "7号" in response["text"]
    events = village(change, quote, ("talk", "过。"), "vote:4")["events"]
    assert any(e.get("pledge") == 2 and e["actor"] == 5 for e in events)
    assert any(e["target"] == 4 and e["actor"] == 5 and e["text"] == "放逐" for e in events)
    assert not any(e["actor"] == 5 and "刚才问我那票，我还认" in e["text"] for e in events)


def test_custom_opening_question_and_visible_evidence_chain():
    def village(*steps):
        return run("stay", "vote:5", *steps, role="Villager", seed=0)

    opener = ("press:3", "是谁给七号报的查杀？")
    question, reply = village(opener)["events"][-2:]
    assert question["addressed"] == 3 and reply.get("pledge")
    assert "5号" in reply["text"] and "7号" in reply["text"]
    first = ("press:3", "如果七号翻好人呢？")
    conditional = village(opener, first)["events"][-1]
    assert "7号" in conditional["text"] and "5号" in conditional["text"]
    compare = village(opener, first, ("press:3", "五号和七号，你更信谁？"))["events"][-1]
    assert "7号" in compare["text"] and "5号" in compare["text"]
    assert len({reply["text"], conditional["text"], compare["text"]}) == 3
    for speech in ("", " " * 4, "问" * 141):
        with pytest.raises(IllegalMove):
            village(("press:3", speech))


def test_private_strategy_orders_expire_and_cannot_be_created_by_speech():
    from backend.engine.models import EventType
    from backend.engine.models import Phase

    game = QuickTable(6, 9, "play", "Werewolf", [])
    game.state.day = 1
    game.state.phase = Phase.NIGHT_WOLF_ACTION
    game._log(
        EventType.PRIVATE_INFO,
        "private",
        {"actor_id": "6", "kind": "cover", "target_id": "1", "speech": "测试"},
        visible_to=["1", "6", "9"],
    )
    game.state.day = 2
    game.state.phase = Phase.DAY_SPEECH
    game._log(
        EventType.CHAT_MESSAGE, "public", {"actor_id": "6", "speech": "我来保1号。", "kind": "cover", "target_id": "1"}
    )
    assert "我保1号" not in game._ask(game.state.player("6"), "TALK").speech


def test_temperament_changes_votes_under_the_same_pressure_and_debt():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.engine.models import Role

    def decisions(seat, day):
        # Hold alignment, ballot options, pressure source and RNG constant.
        game = QuickTable(0, 9, "watch", None, [])
        me = game.state.player(str(seat))
        from backend.engine.models import Alignment

        me.role = Role.VILLAGER
        me.alignment = Alignment.VILLAGE
        game.state.day = 1
        game.state.phase = Phase.DAY_SPEECH
        game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": "1", "speech": f"我怀疑{seat}号。"})
        game.state.day = day
        line = game._ask(me, "TALK").speech
        game.state.phase = Phase.DAY_VOTE
        return line, [game._ask(me, "VOTE").target_id for _ in range(40)].count("1")

    assert decisions(3, 1)[1] > decisions(2, 1)[1] + 20
    line, votes = decisions(4, 2)
    assert "第1天" in line and "1号" in line
    assert votes > decisions(3, 2)[1] + 20


def test_council_order_independence_lone_wolf_and_invalid_targets():
    agreement = run("cover:1", "plot:2")
    assert all(o["type"] == "attack" for o in agreement["prompt"]["options"])
    for order in ("plot:9", "bluff:6:9", "bluff:1:3", "cover:4", "plot:77", "intent:3"):
        with pytest.raises(IllegalMove):
            run(order)
    game = QuickTable(6, 9, "play", "Werewolf", [])
    game.state.player("6").alive = False
    game.state.player("9").alive = False
    assert all(o["type"] == "attack" for o in game.play_turn()["prompt"]["options"])


def test_private_council_and_debate_survive_ack_loss_and_reject_stale_moves(monkeypatch):
    import json

    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches import table_service

    monkeypatch.setattr(table_service.secrets, "randbits", lambda bits: 6)
    root = "/api/v1/tables"
    with TestClient(app) as client:
        path = root + "/" + client.post(root, json={"mode": "play", "count": 9, "role": "Werewolf"}).json()["id"]

        def read():
            return json.loads(client.get(path + "/stream").text.split("data: ", 1)[1])

        for i, option in enumerate(("plot:2", "bluff:6:3", "attack:2", "stay", "vote:5", "ask:3", "press:3")):
            move = {"revision": i, "option": option, "speech": "为什么？" if option.startswith("press") else ""}
            assert client.post(path + "/moves", json=move).status_code == 200
            snap = read()
            assert snap["revision"] == i + 1
            assert client.post(path + "/moves", json=move).status_code == 200
            assert client.post(path + "/moves", json={**move, "option": "other"}).status_code == 409
            assert snap == read()
        assert len([e for e in snap["events"] if e["kind"] == "whisper"]) == 5
        assert len([e for e in snap["events"] if e.get("retort")]) == 1
        assert TestClient(app).get(path + "/stream").status_code == 404


def test_false_clearance_is_a_private_order_and_public_claim_only_on_new_tables():
    assert "gold:6:1" not in ids(run(version=6))
    new = run(version=7)
    assert {k for k in ids(new) if k.startswith("gold:")} == {"gold:6:1", "gold:6:9", "gold:9:1", "gold:9:6"}
    for invalid in ("gold:6:6", "gold:1:9", "gold:2:1", "gold:6:4"):
        with pytest.raises(IllegalMove):
            run(invalid, version=7)
    plan = ["plot:2", "gold:6:1"]
    with pytest.raises(IllegalMove):
        run(*plan, "cover:9", version=7)
    day = run(*plan, "attack:2", "stay", "vote:5", ("talk", "过。"), version=7)
    assert any(e.get("order") == "gold" and e["private"] for e in day["events"])
    assert any(e["kind"] == "speech" and e["actor"] == 6 and "验了1号，是好人" in e["text"] for e in day["events"])
    assert not any(e["kind"] == "check" or e.get("order") and not e["private"] for e in day["events"])


def test_coordinated_wolves_do_not_always_target_the_last_nonwolf_for_a_bluff():
    targets = set()
    for seed in range(50):
        game = QuickTable(seed, 9, "watch", None, [], bot_version=7)
        events = game.play_turn()["events"]
        targets.update(e["target"] for e in events if e.get("order") == "bluff")
    assert len(targets) >= 5 and min(targets) <= 3


@pytest.mark.parametrize("count", [8, 9])
def test_first_night_strategy_is_not_fixed_by_the_lowest_wolf_seat(count):
    # Seat 1 used to make a coordinated clearance impossible. All wolves
    # should be eligible to speak and the same journal must always replay.
    variants = set()
    for seed in range(80):

        def opening(version, seed=seed):
            return QuickTable(seed, count, "watch", None, [], bot_version=version).play_turn()

        table = opening(9)
        pack = [p["seat"] for p in table["players"] if p["role"] == "Werewolf"]
        if 1 not in pack:
            continue
        plans = [e for e in table["events"] if e.get("order") == "gold"]
        assert not any(e.get("order") == "gold" for e in opening(8)["events"])
        if not plans:
            variants.add("other")
            continue
        assert len(plans) == 1
        plan = plans[0]
        assert plan["private"] and plan["day"] == 1
        assert {plan["actor"], plan["target"]} <= set(pack) and plan["actor"] != plan["target"]
        assert opening(9) == table
        variants.add(pack.index(plan["actor"]))
    assert variants == {"other", *range(count - 6)}


@pytest.mark.parametrize(
    "claimant,question,acknowledgment",
    [
        (6, "要是3号翻了狼，你怎么解释这张金水？", "3号的金水是我发的"),
        (7, "要是5号翻了好人，你怎么解释这张查杀？", "5号的查杀是我报的"),
    ],
)
def test_claimant_owns_their_public_report_under_pressure_and_legacy_games_replay(claimant, question, acknowledgment):
    def challenge(version, who):
        day = run("stay", "vote:5", (f"press:{who}", question), role="Villager", seed=0, version=version)
        answer = day["events"][-1]
        assert answer["actor"] == who and answer["pledge"]
        return answer

    previous = challenge(9, claimant)
    latest = challenge(10, claimant)
    assert acknowledgment in latest["text"]
    assert "回头找报查杀的" not in latest["text"] and "没听到" not in latest["text"]
    assert latest["pledge"] == previous["pledge"]
    assert acknowledgment not in challenge(10, 2)["text"]
    assert acknowledgment not in previous["text"]
