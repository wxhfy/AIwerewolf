"""Test actual model messages, including the post-pruning factorial probe and closed-choice repair."""

import json
from dataclasses import replace

import pytest

from scripts.experiments.pack_ab import PackPlanner
from tests.test_night_council import frame
from tests.test_night_council import night
from tests.test_public_discussion import CTX
from tests.test_public_discussion import ballot
from tests.test_public_discussion import talk


class Capture:
    supports_tool_calling = False

    def __init__(self, *ids):
        self.ids = iter(ids)
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append((json.loads(messages[1]["content"].split("\n")[-1]), kwargs))
        content = json.dumps({"option_id": next(self.ids), "response": {}, "reasoning": "独立判断"})
        return {"choices": [{"message": {"content": content}}]}


def test_actual_night_wire_honors_factorial_interventions_and_preserves_grounding():
    req = replace(
        night(ballot(1, "id4", "id2"), talk(2, "id3", "等4号解释。"), talk(3, "id4", "保密", visibility="private")),
        knowledge_context=({"source": "track_c", "version": "advice-v2", "content": ["逐一比较"]},),
        agent_profile={"persona": {"courage": "bold", "memory_bias": "selective"}},
    )
    wires = []
    for visible in (True, False):
        for reverse in (False, True):
            client = Capture("attack-seat-4")
            planner = PackPlanner(client, reveal=visible, reverse_options=reverse)
            expected = planner._prompt_payload(req, CTX)
            action = planner.next_step(req, CTX).action_selection
            assert len(client.calls) == 1
            wire, kwargs = client.calls[0]
            assert "tools" not in kwargs
            assert all("id" + str(n) not in str(wire) for n in range(1, 5))
            assert action.option_id == "attack:id4" and not action.metadata["policy_overridden"]
            assert action.reasoning == "独立判断"
            assert req.action_space.options[-1].option_id == "attack:id4"
            assert frame(wire) == frame(expected)
            assert wire["action_options"] == [
                {"option_id": f"attack-seat-{o['target_seat']}", "target_seat": o["target_seat"]}
                for o in expected["action_options"]
            ]
            context = wire["decision_context"]
            assert context["external_knowledge"][0]["content"] == ["逐一比较"]
            assert context["identity"]["role"] == "Werewolf"
            assert wire["agent_profile"]["persona"]["courage"] == "bold"
            assert "保密" not in str(wire)
            assert "等4号解释" in str(context["public_timeline"])
            assert frame(wire)["night_evidence"][0]["voter_seat"] == 4
            assert bool(frame(wire)["proposals"]) is visible
            assert list(wire)[-1] == "night_choice"
            summary = wire.pop("night_choice")
            if visible:
                assert "3号获1票（attack-seat-3）" in summary and "另选" in summary
                assert "attack-seat-4" not in summary
            else:
                assert summary == "没有可见的队友提议，独立选择目标。"
            frame(wire)["proposals"] = []
            if reverse:
                wire["action_options"].reverse()
            wires.append(wire)
    assert all(wire == wires[0] for wire in wires)


@pytest.mark.parametrize("invalid", ["attack-seat-2", "attack:id4", "attack-seat-04"])
def test_illegal_alias_is_repaired_once_in_the_same_option_order(invalid):
    req = night()
    client = Capture(invalid, "attack-seat-3")
    choice = PackPlanner(client, reveal=False, reverse_options=True).next_step(req, CTX).action_selection
    assert choice.option_id == "attack:id3" and choice.metadata["repair_used"] and not choice.metadata["fallback_used"]
    first, repair = [entry[0] for entry in client.calls]
    assert repair["legal_options"] == [o["option_id"] for o in first["action_options"]]
    assert invalid not in str(repair)


def test_tool_mode_keeps_original_action_space():
    client = Capture("attack:id3")
    client.supports_tool_calling = True
    req = night()
    choice = PackPlanner(client, reveal=True).next_step(req, CTX).action_selection
    assert choice.option_id == "attack:id3" and not choice.metadata["repair_used"]
    ((wire, kwargs),) = client.calls
    options = [o["option_id"] for o in wire["action_options"]]
    assert set(options) == {"attack:id3", "attack:id4"}
    assert kwargs["tools"][0]["function"]["parameters"]["properties"]["option_id"]["enum"] == options


def test_duplicate_seats_do_not_merge_two_legal_targets():
    req = night()
    req.information_state.observation["players"][3]["seat"] = 3
    client = Capture("attack:id4")
    selection = PackPlanner(client, reveal=True).next_step(req, CTX).action_selection
    assert selection.option_id == "attack:id4" and not selection.metadata["repair_used"]
    assert {item["option_id"] for item in client.calls[0][0]["action_options"]} == {"attack:id3", "attack:id4"}


def test_wolf_king_retains_public_role_configuration_and_confirmed_teammates():
    req = night(role="WhiteWolfKing")
    roles = {"WhiteWolfKing": 1, "Werewolf": 1, "Villager": 2}
    req = replace(req, domain_metadata={**req.domain_metadata, "role_configuration": roles})
    client = Capture("attack-seat-4")
    PackPlanner(client, reveal=False).next_step(req, CTX)
    ctx = client.calls[0][0]["decision_context"]
    assert ctx["identity"]["role"] == "WhiteWolfKing"
    assert ctx["game_contract"]["role_configuration"] == roles
    pack = next(f for f in ctx["confirmed_private_facts"] if f["kind"] == "known_wolf_teammates")
    assert [p["seat"] for p in pack["players"]] == [2]


def test_night_objective_requests_exact_option_first_without_numeric_examples():
    from backend.domains.werewolf.night_council import NIGHT_INSTRUCTION

    # A worked numeric example would itself bias the choice.
    example = json.loads(NIGHT_INSTRUCTION[NIGHT_INSTRUCTION.index("{") :])
    assert list(example) == ["option_id", "response", "reasoning"]
    assert not any(c.isdigit() for c in NIGHT_INSTRUCTION)


@pytest.mark.parametrize("targets", [(4, 3), (3, 3)])
def test_vote_summary_stays_independent_of_option_order_and_does_not_force_a_choice(targets):
    req = night(proposals=targets)
    for reverse in (True, False):
        client = Capture("attack-seat-4")
        choice = PackPlanner(client, reveal=True, reverse_options=reverse).next_step(req, CTX).action_selection
        assert choice.option_id == "attack:id4"
        assert not choice.metadata["policy_overridden"]
        summary = client.calls[0][0]["night_choice"]
        if targets == (4, 3):
            assert (
                "分票" in summary and "3号获1票（attack-seat-3）" in summary and "4号获1票（attack-seat-4）" in summary
            )
        else:
            assert "分票" not in summary and "3号获2票（attack-seat-3）" in summary and "集火" in summary
        assert "另选" in summary
        masked = Capture("attack-seat-4")
        PackPlanner(masked, reveal=False, reverse_options=reverse).next_step(req, CTX)
        assert masked.calls[0][0]["night_choice"] == "没有可见的队友提议，独立选择目标。"
