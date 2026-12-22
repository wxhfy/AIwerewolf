"""Only finished tables may replay a paired, read-only continuation of a public ballot."""

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.application.matches import table_service
from backend.application.matches.quick import QuickTable
from tests.test_quick_table import ROOT
from tests.test_quick_table import read_table


def finish(seed=1274836067, mode="watch", role=None, count=9):
    game = {"mode": mode, "count": count, "seed": seed, "role": role, "moves": [], "bot_version": 6}
    for _ in range(90):
        table = QuickTable(**game).play_turn()
        if table["winner"]:
            return game, table
        choice = table["prompt"]["options"][0]
        game["moves"].append({"option": choice["id"], "speech": "过。" if choice["type"] == "talk" else ""})
    pytest.fail("expected a terminal table")


@pytest.mark.parametrize("version,seed,seq,target,actor,old", [(8, 1274836067, 35, 2, 3, 5), (9, 5, 36, 3, 2, 1)])
def test_end_to_end_trial_is_private_and_does_not_write_the_table(monkeypatch, version, seed, seq, target, actor, old):
    monkeypatch.setattr(table_service, "CURRENT_BOT_VERSION", version)
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: seed)
    with TestClient(app) as client:
        path = ROOT + "/" + client.post(ROOT, json={"mode": "watch"}).json()["id"]
        url = path + "/branches"
        edit = {"vote_seq": seq, "target": target}
        assert client.post(url, json=edit).status_code == 409
        for n in range(2):
            assert client.post(path + "/moves", json={"revision": n, "option": "next"}).status_code == 200
        before = read_table(client, path)
        assert before["winner"] == "wolf"
        assert TestClient(app).post(url, json=edit).status_code == 404
        for bad in (
            {"vote_seq": 1},
            {"target": True},
            {"target": actor},
            {"target": old},
            {"seed": 123},
            {"vote_seq": 9999},
        ):
            assert client.post(url, json={**edit, **bad}).status_code == 422
        reply = client.post(url, json=edit)
        assert reply.status_code == 200
        assert "no-store" in reply.headers["cache-control"]
        pair = reply.json()
        assert set(pair) == {"control", "changed"}
        assert pair["control"]["winner"] == before["winner"]
        assert pair == client.post(url, json=edit).json()
        assert read_table(client, path) == before
        for arm in pair.values():
            assert set(arm) == {"events", "winner"}
            assert arm["events"][-1]["kind"] == "end"
            assert all(not e["private"] and e["kind"] not in {"check", "whisper"} for e in arm["events"])
            assert [e["seq"] for e in arm["events"]] == list(range(1, 1 + len(arm["events"])))
        assert pair["changed"]["events"][0]["phase"] == "DAY_PK_SPEECH"
        assert pair["control"]["events"][0]["phase"] == "DAY_RESOLVE"
        assert any(e["text"] == "加赛" for e in pair["changed"]["events"])


def test_automatic_takeover_consumes_no_future_human_commands():
    from backend.application.matches.table_branches import compare_branches

    game, table = finish(1, "play", "Villager")
    original = deepcopy((game, table))
    ballot = next(e for e in table["events"] if e["phase"] == "DAY_VOTE" and e["kind"] == "vote")
    target = next(
        e["actor"]
        for e in table["events"]
        if e["kind"] == "vote"
        and e["phase"] == "DAY_VOTE"
        and e["day"] == ballot["day"]
        and e["actor"] not in {ballot["actor"], ballot["target"]}
    )
    pair = compare_branches(game, table, ballot["seq"], target)
    assert (game, table) == original
    assert all(arm["winner"] and arm["events"][-1]["kind"] == "end" for arm in pair.values())
    # The fork applies after collecting all votes, so even a change to a bot's
    # ballot must not accidentally feed later human choices to either arm.
    moves = game["moves"]
    assert any(m["option"] == "next" for m in moves)
    cut = next(i for i, m in enumerate(moves) if m["option"] == "next")
    moves[cut:] = [{"option": "invalid_future_command"}]
    assert compare_branches(game, table, ballot["seq"], target) == pair
    table["events"][0]["text"] = "different version"
    with pytest.raises(ValueError):
        compare_branches(game, table, ballot["seq"], target)


def test_sheriff_vote_can_change_the_winner_without_changing_the_exile():
    from backend.application.matches.table_branches import compare_branches

    game, table = finish(1866542167, count=10)
    vote = table["events"][106]
    assert (vote["day"], vote["actor"], vote["weight"], vote["target"]) == (3, 4, 1.5, 10)
    pair = compare_branches(game, table, vote["seq"], 8)
    for key, winner, successor in (("control", "village", 8), ("changed", "wolf", 10)):
        arm = pair[key]
        assert next(e["target"] for e in arm["events"] if e["kind"] == "death") == 4
        assert next(e["target"] for e in arm["events"] if e["kind"] == "badge") == successor
        assert arm["winner"] == winner
    # A spectator run already uses the same policy. Verify every public event, not just the winner.
    end = max(e["seq"] for e in table["events"] if e["day"] == 3 and e["kind"] == "vote")
    remaining = [e for e in table["events"][end:] if not e["private"]]
    assert pair["control"]["events"] == [dict(e, seq=i) for i, e in enumerate(remaining, 1)]


def test_night_plan_only_changes_legal_simulated_moves_after_the_ballot():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.table_branches import compare_branches

    game, table = finish()
    original = deepcopy((game, table))
    pair = compare_branches(game, table, 35, 2)

    def plan(*edits):
        return compare_branches(game, table, 35, 2, {"path": "changed", "edits": list(edits)})

    preview = plan()
    assert preview["control"] == pair["control"]
    choices = preview["changed"].pop("night_choices")
    assert preview["changed"].pop("ballot_choices")
    assert preview["changed"].pop("attacks") == {"2": 6}
    assert preview == pair and choices
    roles = {p["seat"]: p["role"] for p in table["players"]}
    for choice in choices:
        assert set(choice) == {"day", "seat", "base", "options"}
        assert choice["day"] > table["events"][34]["day"]
        assert choice["base"] in choice["options"] and len(choice["options"]) >= 2
        assert roles[choice["seat"]] in {"Seer", "Werewolf", "Witch", "Guard", "WhiteWolfKing"}
        if roles[choice["seat"]] == "Werewolf":
            assert all(roles[int(o.split(":")[1])] != "Werewolf" for o in choice["options"])
    choice = choices[0]
    edit = {
        "seat": choice["seat"],
        "day": choice["day"],
        "option": next(o for o in choice["options"] if o != choice["base"]),
    }
    result = plan(edit)
    assert result["control"] == pair["control"]
    assert result == plan(edit)
    assert all(not e["private"] for e in result["changed"]["events"])
    assert result["changed"]["events"][-1]["kind"] == "end"
    assert (game, table) == original
    for bad in ({"seat": 12}, {"day": 1}, {"day": 10}, {"option": choice["base"]}, {"option": "invalid"}):
        with pytest.raises(IllegalMove):
            plan({**edit, **bad})
    with pytest.raises(IllegalMove):
        plan(edit, edit)


@pytest.mark.parametrize("version,seed,seq,target", [(8, 1274836067, 35, 2), (9, 5, 36, 3)])
def test_night_plan_is_owner_only_and_the_server_owns_all_candidates(monkeypatch, version, seed, seq, target):
    monkeypatch.setattr(table_service, "CURRENT_BOT_VERSION", version)
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: seed)
    with TestClient(app) as client:
        path = ROOT + "/" + client.post(ROOT, json={"mode": "watch"}).json()["id"]
        url = path + "/branches"
        edit = {"vote_seq": seq, "target": target, "night_plan": {"path": "control", "edits": []}}
        assert client.post(url, json=edit).status_code == 409
        for n in range(10):
            before = read_table(client, path)
            if before["winner"]:
                break
            assert client.post(path + "/moves", json={"revision": n, "option": "next"}).status_code == 200
        assert before["winner"]
        assert TestClient(app).post(url, json=edit).status_code == 404
        response = client.post(url, json=edit)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        assert "night_choices" not in response.json()["changed"]
        choice = response.json()["control"]["night_choices"][0]
        option = next(o for o in choice["options"] if o != choice["base"])
        action = {"day": choice["day"], "seat": choice["seat"], "option": option}
        edit["night_plan"]["edits"] = [action]
        assert client.post(url, json=edit).status_code == 200
        for bad in ({"seat": True}, {"day": 1}, {"option": "witch:poison:13"}, {"role": "Seer"}):
            edit["night_plan"]["edits"] = [{**action, **bad}]
            assert client.post(url, json=edit).status_code == 422
        plan = {"path": "control", "edits": []}
        mixed = {"vote_seq": seq, "target": target, "plan": plan}
        ballot = client.post(url, json=mixed).json()["control"]["ballot_choices"][0]
        option = next(o for o in ballot["options"] if o != ballot["base"])
        item = {k: ballot[k] for k in ("day", "round", "seat")}
        plan["edits"] = [{**item, "option": option}]
        assert client.post(url, json=mixed).status_code == 200
        assert client.post(url, json={**mixed, "night_plan": plan}).status_code == 422
        for bad in ({"round": "badge"}, {"seat": False}, {"weight": 1.5}, {"day": 11}):
            plan["edits"] = [{**item, "option": option, **bad}]
            assert client.post(url, json=mixed).status_code == 422
        assert read_table(client, path) == before


def test_two_nights_recompute_guard_options_and_can_reverse_the_winner():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.table_branches import compare_branches

    game, table = finish(1866542167, count=10)
    original = deepcopy((game, table))

    def play(*edits):
        return compare_branches(game, table, 38, 10, {"path": "control", "edits": list(edits)})

    def fourth_night(pair):
        return next(c for c in pair["control"]["night_choices"] if c["day"] == 4 and c["seat"] == 3)

    baseline = play()
    assert "guard:3" in fourth_night(baseline)["options"]
    guard_self = {"day": 3, "seat": 3, "option": "guard:3"}
    once = play(guard_self)
    assert "guard:3" not in fourth_night(once)["options"]
    assert "guard:8" in fourth_night(once)["options"]
    with pytest.raises(IllegalMove):
        play(guard_self, {**guard_self, "day": 4})
    twice = play(guard_self, {"day": 4, "seat": 3, "option": "guard:8"})
    assert baseline["control"]["winner"] == once["control"]["winner"] == "village"
    assert twice["control"]["winner"] == "wolf"
    assert baseline["changed"] == once["changed"] == twice["changed"]
    assert (game, table) == original


def test_revote_after_a_tied_fork_is_recomputed_and_only_tied_candidates_count():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.table_branches import compare_branches

    game, table = finish()

    def play(*edits):
        return compare_branches(game, table, 35, 2, {"path": "changed", "edits": list(edits)})["changed"]

    base = play()
    revote = [choice for choice in base["ballot_choices"] if choice["day"] == 1]
    assert {c["seat"] for c in revote} == {1, 3, 4, 6, 7, 8, 9}
    assert all(c["round"] == "pk" and c["options"] == ["vote:2", "vote:5"] for c in revote)
    change = {"day": 1, "round": "pk", "seat": 1, "option": "vote:2"}
    vote = next(e for e in play(change)["events"] if e["kind"] == "vote")
    assert (vote["day"], vote["actor"], vote["target"], vote["text"], vote["weight"]) == (1, 1, 2, "加赛", 1.5)
    for bad in ({"round": "vote"}, {"round": "night"}, {"seat": 5}, {"option": "vote:4"}, {"option": "vote:5"}):
        with pytest.raises(IllegalMove):
            play({**change, **bad})
    with pytest.raises(IllegalMove):
        play(change, change)


def test_mixed_edits_follow_live_badge_and_reject_eliminated_voters():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.table_branches import compare_branches

    game, table = finish(1866542167, count=10)
    original = deepcopy((game, table))

    def play(*edits):
        return compare_branches(game, table, 38, 10, {"path": "control", "edits": list(edits)})

    night = {"day": 3, "round": "night", "seat": 3, "option": "guard:3"}
    ballot = {"day": 3, "round": "vote", "seat": 4, "option": "vote:8"}
    once = play(night)
    twice = play(night, ballot)
    assert once["changed"] == twice["changed"]
    assert "attacks" not in twice["changed"]
    assert once["control"]["winner"] == "village" and twice["control"]["winner"] == "wolf"
    votes = [e for e in twice["control"]["events"] if e["kind"] == "vote" and e["day"] == 3]
    assert [(v["actor"], v["target"]) for v in votes if v["weight"] == 1.5] == [(4, 8)]
    # 同一天仍然放逐 4 号，第四夜的刀口也不变。但警徽改传 10 号，
    # 次日新的警长 5 号带着 1.5 票把结果从放逐 5 号扭成放逐 3 号。
    assert once["control"]["attacks"] == twice["control"]["attacks"]
    for run, successor, holder, exile in ((once, 8, 7, 5), (twice, 10, 5, 3)):
        events = run["control"]["events"]
        assert [e["target"] for e in events if e["kind"] == "badge" and e["actor"] == 4] == [successor]
        assert [e["target"] for e in events if e["kind"] == "death" and e["text"].startswith("被放逐")][-2:] == [
            4,
            exile,
        ]
        choices = run["control"]["ballot_choices"]
        assert [c["seat"] for c in choices if c["day"] == 4 and c["weight"] == 1.5] == [holder]
    # 原本可改的第四日票，在前一步导致路线改变后可能等于策略默认值。
    obsolete = {"day": 4, "round": "vote", "seat": 7, "option": "vote:3"}
    assert play(night, obsolete)["control"]["winner"]
    with pytest.raises(IllegalMove):
        play(night, ballot, obsolete)
    assert all(c["day"] > 1 for c in twice["control"]["ballot_choices"])
    assert all(int(day) > 1 for day in twice["control"]["attacks"])
    for bad in ({"seat": 1}, {"option": "vote:4"}, {"option": "vote:6"}, {"option": "vote:10"}):
        with pytest.raises(IllegalMove):
            play(night, {**ballot, **bad})
    with pytest.raises(IllegalMove):
        play(ballot, night)
    assert (game, table) == original


def test_compare_all_legal_replies_from_one_turn_matches_independent_continuations():
    from backend.application.matches.quick import IllegalMove
    from backend.application.matches.table_branches import compare_branches

    game, table = finish(1866542167, count=10)
    night = {"day": 3, "round": "night", "seat": 3, "option": "guard:3"}
    point = {"day": 3, "round": "vote", "seat": 4}
    plan = {"path": "control", "edits": [night]}
    original = deepcopy((game, table, plan))

    def replay(**changes):
        return compare_branches(game, table, 38, 10, {**plan, **changes})

    base = replay()
    variants = replay(explore=point)
    assert variants == replay(explore=point)
    alternatives = variants["control"].pop("alternatives")
    assert variants == base
    assert base["control"]["winner"] == "village"
    assert [a["option"] for a in alternatives] == ["vote:3", "vote:5", "vote:7", "vote:8"]
    for candidate in alternatives:
        assert set(candidate) == {"option", "events", "attacks", "winner"}
        assert candidate["winner"] == "wolf"
        assert candidate["events"][-1]["text"] == "wolves_reached_parity"
        assert not any(e["private"] or e["kind"] in {"speech", "vote", "check", "whisper"} for e in candidate["events"])
        full = replay(edits=[night, {**point, "option": candidate["option"]}])["control"]
        assert candidate["attacks"] == full["attacks"]
        assert candidate["winner"] == full["winner"]
        assert candidate["events"] == [
            e for e in full["events"] if e["kind"] in {"day", "night", "death", "news", "reveal", "badge", "end"}
        ]
    for bad in ({"round": "night"}, {"day": 2}, {"round": "pk"}, {"seat": 1}, {"day": 7}):
        with pytest.raises(IllegalMove):
            replay(explore={**point, **bad})
    assert (game, table, plan) == original


def test_compare_replies_uses_only_options_at_the_current_revote(monkeypatch):
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: 1274836067)
    monkeypatch.setattr(table_service, "CURRENT_BOT_VERSION", 6)
    with TestClient(app) as client:
        path = ROOT + "/" + client.post(ROOT, json={"mode": "watch"}).json()["id"]
        url = path + "/branches"
        point = {"day": 1, "round": "pk", "seat": 1}
        plan = {"path": "changed", "edits": [], "explore": point}
        body = {"vote_seq": 35, "target": 2, "plan": plan}
        assert client.post(url, json=body).status_code == 409
        for n in range(2):
            assert client.post(path + "/moves", json={"revision": n, "option": "next"}).status_code == 200
        original = read_table(client, path)
        assert TestClient(app).post(url, json=body).status_code == 404
        response = client.post(url, json=body)
        assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
        result = response.json()
        assert "alternatives" not in result["control"]
        assert [row["option"] for row in result["changed"]["alternatives"]] == ["vote:2"]
        for bad in ({"seat": 5}, {"seat": True}, {"round": "vote"}, {"options": ["vote:6"]}, {"day": 11}):
            plan["explore"] = {**point, **bad}
            assert client.post(url, json=body).status_code == 422
        assert read_table(client, path) == original
