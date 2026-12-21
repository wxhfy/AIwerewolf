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


def test_end_to_end_trial_is_private_and_does_not_write_the_table(monkeypatch):
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: 1274836067)
    with TestClient(app) as client:
        path = ROOT + "/" + client.post(ROOT, json={"mode": "watch"}).json()["id"]
        url = path + "/branches"
        edit = {"vote_seq": 35, "target": 2}
        assert client.post(url, json=edit).status_code == 409
        for n in range(2):
            assert client.post(path + "/moves", json={"revision": n, "option": "next"}).status_code == 200
        before = read_table(client, path)
        assert before["winner"] == "wolf"
        assert TestClient(app).post(url, json=edit).status_code == 404
        for bad in ({"vote_seq": 1}, {"target": True}, {"target": 3}, {"target": 5}, {"seed": 123}, {"vote_seq": 9999}):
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


def test_night_plan_is_owner_only_and_the_server_owns_all_candidates(monkeypatch):
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: 1274836067)
    with TestClient(app) as client:
        path = ROOT + "/" + client.post(ROOT, json={"mode": "watch"}).json()["id"]
        url = path + "/branches"
        edit = {"vote_seq": 35, "target": 2, "night_plan": {"path": "control", "edits": []}}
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
