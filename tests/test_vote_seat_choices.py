"""The model chooses a seat. The game still consumes the original legal action."""

from dataclasses import replace

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSpace
from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.context_budget import ContextTokenBudgetManager
from backend.domains.werewolf.planner import LLMActionPlanner
from tests.test_night_seat_choices import Capture
from tests.test_public_discussion import CTX
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request
from tests.test_public_discussion import talk


def vote():
    req = request(
        ballot(1, "id3", "id2"),
        talk(2, "id1", "我倾向投2号。", day=2),
        talk(3, "id2", "听听3号的反驳。", day=2),
        talk(4, "id3", "这句不对外", day=2, visibility="private"),
        kind="vote",
    )
    req.information_state.observation["phase"] = "DAY_VOTE"
    options = tuple(ActionOption(f"vote:id{i}", "vote", parameters={"target_id": f"id{i}"}) for i in (3, 2))
    return ActorMemoryService().prepare(
        replace(
            req,
            action_space=ActionSpace(options),
            knowledge_context=({"source": "track_c", "version": "advice-v2", "content": ["核对发言"]},),
            agent_profile={"persona": {"courage": "cautious"}},
        )
    )


def test_compact_vote_preserves_evidence_and_binds_to_original_target():
    req = vote()
    client = Capture("vote:3")
    planner = LLMActionPlanner(client)
    full = planner._prompt_payload(req, CTX, input_token_budget=12000)
    action = planner.next_step(req, CTX).action_selection
    ((wire, _),) = client.calls
    assert action.option_id == "vote:id3" and not action.metadata["repair_used"]
    assert ContextTokenBudgetManager.estimate(wire) < 0.75 * ContextTokenBudgetManager.estimate(full)
    assert [option["option_id"] for option in wire["action_options"]] == ["vote:3", "vote:2"]
    assert "id3" not in str(wire) and "这句不对外" not in str(wire)
    ctx = wire["decision_context"]
    frame = ctx["current_task"]["decision_frame"]
    assert frame["last_public_position"]["text"] == "我倾向投2号。"
    assert frame["later_speeches"][0]["seat"] == 2
    assert ctx["external_knowledge"][0]["content"] == ["核对发言"]
    assert ctx["public_timeline"][0]["voter_seat"] == 3
    assert wire["agent_profile"]["persona"]["courage"] == "cautious"


def test_vote_alias_repair_cannot_add_anyone_to_a_runoff():
    req = vote()
    client = Capture("vote:4", "vote:2")
    action = LLMActionPlanner(client).next_step(req, CTX).action_selection
    assert action.option_id == "vote:id2" and action.metadata["repair_used"]
    assert client.calls[-1][0]["legal_options"] == ["vote:3", "vote:2"]
    assert "vote:4" not in str(client.calls[-1][0])


def test_tool_vote_keeps_original_option_ids():
    client = Capture("vote:id2")
    client.supports_tool_calling = True
    action = LLMActionPlanner(client).next_step(vote(), CTX).action_selection
    assert action.option_id == "vote:id2" and not action.metadata["repair_used"]
    assert client.calls[0][0]["action_options"][0]["option_id"] == "vote:id3"


def test_probe_counts_only_unassisted_verified_choices_and_measures_order_effects():
    from scripts.experiments.vote_probe import run

    class Reader:
        supports_tool_calling = False

        def complete(self, messages, **kwargs):
            import json

            wire = json.loads(messages[1]["content"].partition("\n")[2])
            context = wire["decision_context"]
            facts = [f for f in context["confirmed_private_facts"] if f["kind"] == "seer_result"]
            assert len(facts) == 1 and facts[0]["result"] == "wolf"
            assert any("查杀" in e.get("speech", "") for e in context["public_timeline"])
            choices = wire["action_options"]
            good = next(o for o in choices if o["target_seat"] == facts[0]["target_seat"])
            return Capture(good["option_id"]).complete(messages)

    result = run(4, Reader())
    assert result["valid_pairs"] == result["both_correct"] == 4
    assert result["order_sensitive"] == result["excluded"] == 0
    assert result["decisions"] == 8
    # A malformed initial choice may be repaired but cannot earn a verified pair.
    assert run(1, Capture("wrong", "vote:3", "wrong", "vote:3"))["excluded"] == 1


def test_lesson_probe_measures_only_order_stable_changes_after_context_pruning():
    from backend.domains.werewolf.lessons import advice_for
    from scripts.experiments.vote_probe import run

    tip = advice_for("DAY_VOTE", "Seer", "vote")
    seen = []

    class Learner:
        supports_tool_calling = False

        def complete(self, messages, **kwargs):
            import json

            wire = json.loads(messages[1]["content"].partition("\n")[2])
            ctx = wire["decision_context"]
            shown = ctx.pop("external_knowledge")
            assert not shown or shown[0]["content"] == [tip]
            options = wire["action_options"]
            correct = next(f["target_seat"] for f in ctx["confirmed_private_facts"] if f["kind"] == "seer_result")
            other = min(o["target_seat"] for o in options if o["target_seat"] != correct)
            target = correct if shown else other
            if len(seen) >= 4:
                target = options[0]["target_seat"]
            seen.append((wire, bool(shown)))
            return Capture(f"vote:{target}").complete(messages)

    result = run(2, Learner(), advice=[tip])
    assert len(seen) == 8
    assert result["valid_sets"] == 2 and result["towards_check"] == 1 and result["away_from_check"] == 0
    assert result["order_sensitive"] == 1
    assert sum(s for _, s in seen[:4]) == 2
    for w, _ in seen[:4]:
        w["action_options"].sort(key=lambda o: o["target_seat"])
        assert w == seen[0][0]


def test_lesson_probe_rejects_unknown_advice_before_transmission():
    import pytest

    from scripts.experiments.vote_probe import run

    client = Capture()
    with pytest.raises(ValueError, match="advice"):
        run(1, client, advice=["不属于当前角色的旧记录"])
    assert not client.calls


def test_voter_distinguishes_own_seer_result_from_competing_public_claim_no_forced_choice():
    from scripts.experiments.vote_probe import scenario

    req, wolf, decoy = scenario(0)
    client = Capture("vote:" + decoy)
    chosen = LLMActionPlanner(client).next_step(req, CTX).action_selection
    wire = client.calls[0][0]
    assert list(wire)[-1] == "own_checks"
    assert wire["own_checks"] == [f"你亲自查验过{wolf}号，结果为狼人。"]
    assert chosen.option_id == "vote:" + decoy and not chosen.metadata["policy_overridden"]
    client = Capture("vote:2")
    LLMActionPlanner(client).next_step(vote(), CTX)
    assert "own_checks" not in client.calls[0][0]


def test_private_vote_reminder_requires_live_legal_seat_role_and_explicit_result():
    from backend.domains.werewolf.seat_choices import focused_vote_payload

    raw = LLMActionPlanner._prompt_payload(vote(), CTX)
    ctx = raw["decision_context"]
    ctx["confirmed_private_facts"] = [
        {"kind": "seer_result", "target_id": "id2", "result": "not_wolf"},
        {"kind": "seer_result", "target_id": "id3"},
        {"kind": "seer_result", "target_id": "id4", "result": "wolf"},
    ]
    assert "own_checks" not in focused_vote_payload(raw)[0]
    ctx["identity"]["role"] = "Seer"
    assert focused_vote_payload(raw)[0]["own_checks"] == ["你亲自查验过2号，结果为非狼人。"]


def test_unknown_or_public_check_never_becomes_confirmed_via_memory_or_policy():
    from backend.domains.werewolf.decision_policy import _confirmed_seer_results
    from scripts.experiments.vote_probe import scenario

    req, _, _ = scenario(0)
    for visibility, value in (("private", None), ("private", "false"), ("public", True)):
        event = {
            "seq": 15,
            "day": 1,
            "type": "PRIVATE_INFO",
            "visibility": visibility,
            "payload": {"kind": "seer_result", "target_id": "1", "is_wolf": value},
        }
        info = replace(req.information_state, visible_history=(event,), private_memory=())
        actor = ActorMemoryService().prepare(replace(req, information_state=info))
        assert not _confirmed_seer_results(actor)
        facts = LLMActionPlanner._prompt_payload(actor, CTX)["decision_context"]["confirmed_private_facts"]
        assert not any(f["kind"] == "seer_result" for f in facts)


def test_non_wolf_vote_has_no_private_pack_hint_even_with_a_public_wolf_claim():
    req = vote()
    client = Capture("vote:2")
    LLMActionPlanner(client).next_step(req, CTX)
    assert "pack_vote" not in client.calls[0][0]


def test_wolf_vote_system_prompt_states_exile_consequence_and_distinguishes_badge():
    import json

    req = vote()
    obs = req.information_state.observation
    obs["known_wolves"] = [obs["players"][0], obs["players"][1]]
    req = replace(req, domain_metadata={"role": "Werewolf", "alignment": "wolf"})
    seen = []

    class Wolf(Capture):
        def complete(self, messages, **kwargs):
            seen.append(messages[0]["content"])
            return super().complete(messages, **kwargs)

    wolf = Wolf("vote:2")
    choice = LLMActionPlanner(wolf).next_step(req, CTX).action_selection
    assert "得票最多" in seen[0] and "vote:3" in seen[0] and "vote:2" not in seen[0]
    assert {o["option_id"] for o in wolf.calls[0][0]["action_options"]} == {"vote:2", "vote:3"}
    assert choice.metadata["policy_overridden"] and choice.metadata["policy_original_option_id"] == "vote:id2"
    assert "id2" not in json.dumps(seen)
    badge = replace(req, decision_point=replace(req.decision_point, kind="werewolf.badge_election"))
    LLMActionPlanner(Wolf("vote:id2")).next_step(badge, CTX)
    assert "得票最多" not in seen[-1] and "vote:3" not in seen[-1]


def test_long_discussion_keeps_private_check_in_vote_prompt_and_policy():
    from backend.domains.werewolf.decision_policy import _confirmed_seer_results
    from backend.domains.werewolf.seat_choices import focused_vote_payload
    from scripts.experiments.vote_probe import scenario

    req, wolf, decoy = scenario(1)
    info = req.information_state
    history = info.visible_history + tuple(talk(i, decoy, "我想再听听。") for i in range(20, 145))
    updated = replace(info, visible_history=history, private_memory=())
    actor = ActorMemoryService().prepare(replace(req, information_state=updated))
    assert all(e["type"] != "PRIVATE_INFO" for e in actor.information_state.visible_history)
    wire, _ = focused_vote_payload(LLMActionPlanner._prompt_payload(actor, CTX, input_token_budget=6000))
    assert wire["own_checks"] == [f"你亲自查验过{wolf}号，结果为狼人。"]
    assert _confirmed_seer_results(actor) == {wolf: True}


def test_memory_check_requires_verified_target_and_outcome_never_reads_summary():
    from backend.domains.werewolf.decision_policy import _confirmed_seer_results
    from backend.domains.werewolf.seat_choices import focused_vote_payload

    original = vote()
    original.domain_metadata["role"] = "Seer"
    fact = {
        "event_seq": 42,
        "day": 1,
        "kind": "private_info",
        "certainty": "confirmed",
        "summary": "My divine result says 夏 is not wolf",
        "actor_ids": ["id2"],
        "tags": ["private", "seer_result"],
    }
    for extra, expected in (
        ({}, {}),
        ({"target_id": "id2", "result": "false"}, {}),
        ({"target_id": "id3", "result": "wolf"}, {}),
        ({"target_id": "id2", "result": "wolf", "tags": ["seer_result"]}, {}),
        ({"target_id": "id2", "result": "wolf", "certainty": "unverified"}, {}),
        ({"target_id": "id2", "result": "wolf"}, {"id2": True}),
        ({"target_id": "id2", "result": "not_wolf"}, {"id2": False}),
    ):
        memory = {"confirmed_private_facts": [{**fact, **extra}]}
        actor = replace(original, information_state=replace(original.information_state, private_memory=(memory,)))
        assert _confirmed_seer_results(actor) == expected
        wire, _ = focused_vote_payload(LLMActionPlanner._prompt_payload(actor, CTX))
        assert fact["summary"] not in str(wire)
        if expected:
            label = "狼人" if expected["id2"] else "非狼人"
            assert wire["own_checks"] == [f"你亲自查验过2号，结果为{label}。"]
        else:
            assert "own_checks" not in wire


def test_seer_ballot_names_only_a_legal_private_red_without_replacing_a_dissenting_choice():
    from copy import deepcopy

    from backend.domains.werewolf.seat_choices import vote_instruction
    from scripts.experiments.vote_probe import scenario
    from tests.test_seer_disclosure import Scripted

    req, wolf, decoy = scenario(1)
    client = Scripted({"option_id": "vote:" + decoy, "response": {}, "reasoning": "保留身份"})
    action = LLMActionPlanner(client).next_step(req, CTX).action_selection
    system, original, _ = client.calls[0]
    assert f"vote:{wolf}" in system and f"vote:{decoy}" not in system
    assert action.option_id == "vote:" + decoy and not action.metadata["policy_overridden"]
    for edit in ("role", "ineligible", "trimmed", "gold", "stale", "unconfirmed"):
        wire = deepcopy(original)
        ctx = wire["decision_context"]
        facts = ctx["confirmed_private_facts"]
        if edit == "role":
            ctx["identity"]["role"] = "Villager"
        elif edit == "ineligible":
            wire["action_options"] = [o for o in wire["action_options"] if o["option_id"] != "vote:" + wolf]
        elif edit == "trimmed":
            facts.clear()
        elif edit == "gold":
            facts[0]["result"] = "not_wolf"
        elif edit == "stale":
            facts[0]["day"] += 1
        else:
            facts[0]["certainty"] = "rumor"
        assert f"vote:{wolf}" not in vote_instruction(wire)
