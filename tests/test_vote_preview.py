"""Run the same view, memory preparation, context pruning and planner as live seats."""

import pytest

from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.models import Role
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from tests.test_night_seat_choices import Capture
from tests.test_public_discussion import CTX


def table(size=7):
    players = build_players(get_role_configuration(size), seed=23)
    game = WerewolfGame(seed=23, players=players)
    game.initialize()
    game.state.day = 2
    return game, {p.seat: p for p in players}


def say(game, player, speech):
    game.state.phase = Phase.DAY_SPEECH
    game._log(EventType.CHAT_MESSAGE, "public", {"actor_id": player.id, "speech": speech})


def prepared(game, player):
    game.state.phase = Phase.DAY_VOTE
    req = game.decision_adapter.build_request(
        game.state, player, game.visibility.for_player(game.state, player.id), "VOTE", agent_definition_id="test"
    )
    return ActorMemoryService().prepare(req)


def frame(payload):
    return payload["decision_context"]["current_task"]["decision_frame"]


@pytest.mark.parametrize("tools", [True, False])
def test_sheriff_changes_the_counterfactual_but_not_the_legal_action(tools):
    game, p = table()
    game.state.badge.holder_id = p[1].id
    for voter, target in [(2, 3), (3, 2), (4, 2), (5, 3), (6, 2), (7, 4)]:
        say(game, p[voter], f"我投{target}号。")
    req = prepared(game, p[1])
    client = Capture(f"vote:{p[3].id}" if tools else "vote:3")
    client.supports_tool_calling = tools
    choice = LLMActionPlanner(client, input_token_budget=6000).next_step(req, CTX).action_selection
    preview = frame(client.calls[0][0])["vote_preview"]
    assert preview["unknown"] == 0 and preview["my_weight"] == 1.5
    assert preview["cases"]["3"].startswith("3号最高")
    assert preview["cases"]["4"].startswith("2号最高")
    assert choice.option_id == f"vote:{p[3].id}"
    assert choice.metadata["context_budget"]["vote_preview"] == "included"
    assert not game.state.votes


def test_no_hidden_votes_private_claims_dead_voters_or_role_inference():
    game, p = table()
    p[7].alive = False
    say(game, p[1], "我投4号。")
    say(game, p[2], "我投4号。")
    say(game, p[2], "我改投3号。")
    say(game, p[3], "我不投2号。")
    say(game, p[4], "我投2号。")
    say(game, p[4], "我收回刚才的票。")
    say(game, p[5], "听说他要投2号。")
    say(game, p[6], "我投1号。")
    say(game, p[7], "我投2号。")
    game._log(EventType.CHAT_MESSAGE, "private", {"actor_id": p[5].id, "speech": "我投6号。"}, visible_to=[p[5].id])
    game.state.votes[p[4].id] = p[6].id
    expected = frame(LLMActionPlanner._prompt_payload(prepared(game, p[1]), CTX))["vote_preview"]
    assert expected["unknown"] == 3 and expected["assumed"] == {"2": 3, "6": 1}
    assert "暂" in expected["cases"]["2"] and "加赛" not in expected["cases"]["2"]
    assert set(map(int, expected["cases"])) == {2, 3, 4, 5, 6}
    game.state.votes.clear()
    p[3].role, p[4].role = p[4].role, p[3].role
    assert frame(LLMActionPlanner._prompt_payload(prepared(game, p[1]), CTX))["vote_preview"] == expected


def test_runoff_uses_published_first_ballots_only_from_eligible_voters():
    game, p = table(11)
    idiot = game.state.role_player(Role.IDIOT)
    game.state.abilities.idiot_revealed = True
    rest = [x for x in p.values() if x != idiot]
    me, a, b, other, *dead = rest
    for player in dead:
        player.alive = False
    game.state.pk_targets = [a.id, b.id]
    game.state.phase = Phase.DAY_VOTE
    for voter, target in [(a, b), (b, a), (other, a), (idiot, b), (me, b)]:
        game._log(EventType.VOTE_CAST, "public", {"voter_id": voter.id, "target_id": target.id, "is_pk_vote": False})
    preview = frame(LLMActionPlanner._prompt_payload(prepared(game, me), CTX))["vote_preview"]
    assert preview["assumed"] == {str(other.seat): a.seat}
    assert preview["unknown"] == 0
    assert preview["cases"][str(a.seat)].startswith(f"{a.seat}号最高")
    assert preview["cases"][str(b.seat)] == "再次平票，无人出局"


def test_preview_is_optional_and_pruned_atomically():
    game, p = table()
    say(game, p[3], "如果我投4号呢？")
    req = prepared(game, p[1])
    assert "vote_preview" not in frame(LLMActionPlanner._prompt_payload(req, CTX))
    for voter in range(2, 8):
        say(game, p[voter], f"我投{2 if voter > 4 else 7}号。")
    req = prepared(game, p[1])
    full = LLMActionPlanner._prompt_payload(req, CTX, input_token_budget=12000)
    assert frame(full)["vote_preview"]["cases"]["3"] == "2、7号加赛"
    for budget in range(5500, 1200, -100):
        small = LLMActionPlanner._prompt_payload(req, CTX, input_token_budget=budget)
        if "vote_preview" not in frame(small):
            break
    assert small["context_manifest"]["context_budget"]["vote_preview"] == "pruned"
    assert small["action_options"] == full["action_options"]
    assert small["decision_context"]["confirmed_private_facts"] == full["decision_context"]["confirmed_private_facts"]


def test_preview_probe_masks_only_trial_and_counts_whole_unassisted_sets():
    from scripts.experiments.vote_preview_probe import run
    from scripts.experiments.vote_preview_probe import scenario

    req, goal = scenario(8100)
    legal = {o.parameters["target_id"] for o in req.action_space.options}
    known = {p["id"] for p in req.information_state.observation["known_wolves"]}
    other = next(iter(legal - known - {goal}))
    client = Capture(*[f"vote:{t}" for t in (goal, other, other, other, other, goal)])
    report = run(1, client, seed=8100)
    assert report["towards"] == report["valid_sets"] == 1
    wires = [call[0] for call in client.calls]
    for wire in wires:
        frame(wire).pop("vote_preview", None)
        wire["action_options"].sort(key=lambda o: o["target_seat"])
        wire["pack_vote"]["other_options"].sort()
        assert wire == wires[0]
    assert run(1, Capture(*["wrong", f"vote:{goal}"] * 6), seed=8100)["excluded"] == 1


def test_numeric_synthetic_ids_preserve_seat_references_and_score_audit():
    from backend.domains.werewolf.communication import audit_public_speech
    from scripts.experiments.vote_preview_probe import scenario

    req, _ = scenario(8100)
    speech = "第1天我投10号。现在我投2号。"
    assert audit_public_speech(req, speech).speech == speech
    assert "internal_score_disclosure" in audit_public_speech(req, "狼人概率为0.61").violations


def test_pack_vote_keeps_legal_actions_and_shows_consequences_without_recommending_teammates():
    from scripts.experiments.vote_preview_probe import scenario

    req, goal = scenario(8100)
    obs = req.information_state.observation
    mate = next(p["seat"] for p in obs["known_wolves"] if p["id"] != req.actor.actor_id)
    client = Capture(f"vote:{goal}")
    LLMActionPlanner(client, input_token_budget=6000).next_step(req, CTX)
    wire = client.calls[0][0]
    assert all(s["player_seat"] != mate for s in wire["decision_context"]["inferences"])
    assert len(wire["action_options"]) == 6
    preview = frame(wire)["vote_preview"]
    assert "好人单独最高" in preview["cases"][goal]
    assert "同伴单独最高" in preview["cases"][str(mate)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("你敢跟吗？我投12号。", 12),
        ("我投七号。", 7),
        ("我投2号。要是没中，明天听你的。", 2),
        ("昨天我投了5号。今天我改投4号。", 4),
        ("我投2号？", None),
        ("要是有证据，我投2号。", None),
        ("他说，我投2号。", None),
        ("我投3号。我收回刚才的票。", None),
        ("我投3号。算了，我改投2号。", 2),
        ("我投3号或者4号。", None),
        ("我怀疑3号，想听他解释。", None),
        ("我投2号，我投3号。", None),
    ],
)
def test_only_definite_current_pledges_are_assumptions(text, expected):
    from backend.domains.werewolf.pledges import vote_pledge

    assert vote_pledge(text) == expected


def test_conditional_pack_options_require_complete_assumptions_and_never_remove_legal_seats():
    from scripts.experiments.vote_preview_probe import scenario

    req, goal = scenario(8100)
    preview = req.information_state.observation["vote_preview"]
    assert preview["safe_target_seats"] == [int(goal)]
    game, players = table()
    actor = next(p for p in players.values() if p.alignment.value == "wolf")
    say(game, next(p for p in players.values() if p.id != actor.id and p.seat != 3), "我投3号。")
    partial = prepared(game, actor).information_state.observation["vote_preview"]
    assert partial["unknown"] == 5 and "safe_target_seats" not in partial


def test_three_arm_probe_separates_public_ballot_evidence_from_conditional_guidance():
    from scripts.experiments.vote_preview_probe import run
    from scripts.experiments.vote_preview_probe import scenario

    req, goal = scenario(8200)
    client = Capture(*[f"vote:{goal}"] * 6)
    report = run(1, client, seed=8200)
    assert report["valid_sets"] == 1 and report["decisions"] == 6
    assert all(report[k]["matched_both_orders"] == 1 for k in ("shown", "arithmetic", "hidden"))
    states = []
    for wire, _ in client.calls:
        trial = frame(wire).get("vote_preview", {})
        states.append(("cases" in trial, "safe_target_seats" in trial))
        assert wire["decision_context"]["situation"]["vote_rules"]["my_weight"] == 1.5
    assert sorted(states) == sorted([(True, True), (True, False), (False, False)] * 2)


@pytest.mark.parametrize(
    ("follow_up", "kept"),
    [
        ("你为什么改票？", True),
        ("如果我改投5号，你跟不跟？", True),
        ("他说自己要撤回报票。", True),
        ("我不投5号。", True),
        ("我不再投四号。", False),
        ("我投4号。我不投4号了。", False),
        ("我撤回报票。", False),
    ],
)
def test_follow_up_only_cancels_the_speakers_own_declared_vote(follow_up, kept):
    game, p = table()
    say(game, p[2], "我投4号。")
    say(game, p[2], follow_up)
    say(game, p[3], "我投2号。")
    preview = prepared(game, p[1]).information_state.observation["vote_preview"]
    assert preview["assumed"] == ({"2": 4, "3": 2} if kept else {"3": 2})


def test_unknown_sheriff_can_swing_the_lead_but_cannot_vote_for_self():
    game, p = table()
    for seat in (6, 7):
        p[seat].alive = False
    game.state.badge.holder_id = p[5].id
    say(game, p[2], "我投4号。")
    say(game, p[3], "我投4号。")
    say(game, p[4], "我投5号。")
    preview = prepared(game, p[1]).information_state.observation["vote_preview"]
    assert preview["unknown"] == 1 and "safe_target_seats" not in preview
    assert preview["cases"]["4"] == "4号无法被追平"
    assert preview["cases"]["2"] == "4号暂时领先"
    assert preview["cases"]["5"] == "4、5号暂时并列"
    p[3].alive = False
    preview = prepared(game, p[1]).information_state.observation["vote_preview"]
    assert preview["cases"]["4"] == "4号无法被追平"
    say(game, p[4], "我改投1号。")
    preview = prepared(game, p[1]).information_state.observation["vote_preview"]
    assert preview["cases"]["4"] == "4号暂时领先"
