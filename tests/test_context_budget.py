from __future__ import annotations

import pytest

from backend.domains.werewolf.context_budget import ContextBudgetExceeded
from backend.domains.werewolf.context_budget import ContextTokenBudgetManager


def _payload() -> dict:
    return {
        "context_manifest": {"schema_version": "werewolf.decision_context.v1"},
        "decision_context": {
            "epistemic_contract": {"confirmed_private_facts": "direct"},
            "identity": {"actor_id": "p1", "role": "seer"},
            "game_contract": {"claim_semantics": "attributed"},
            "situation": {"phase": "day", "roster": [{"id": "p1"}, {"id": "p2"}]},
            "confirmed_private_facts": [
                {"kind": "self_role", "role": "seer"},
                {"kind": "seer_result", "target_id": "p2"},
            ],
            "public_timeline": [
                {"kind": "speech", "seq": index, "text": "old speech " + "x" * 100} for index in range(12)
            ]
            + [{"kind": "player_death", "seq": 99, "text": "p3 died"}],
            "public_phase_summaries": [
                {"day": 1, "phase": "day_discussion", "event_count": index + 1} for index in range(3)
            ],
            "public_claims": [{"kind": "speech", "speaker_id": "p2", "text": "claim " + "y" * 100} for _ in range(8)]
            + [{"kind": "role_claim", "speaker_id": "p2", "role": "seer"}],
            "inferences": [{"target_id": "p2", "confidence": 0.2, "summary": "weak" + "z" * 100} for _ in range(6)],
            "agent_state": {
                "active_goals": [{"text": "find the wolf"}],
                "attention_focus": ["p2"],
                "recalled_episodes": [{"text": "old episode " + "r" * 100} for _ in range(3)],
                "social_reads": [{"target_id": "p2", "read": "uncertain"} for _ in range(3)],
            },
            "external_knowledge": [{"content": "general advice " + "a" * 100} for _ in range(2)],
            "current_task": {"decision_frame": {"objective": "choose"}, "prior_reflections": ["old reflection"]},
        },
        "action_options": [{"option_id": "talk", "action_type": "public_speech"}],
        "agent_profile": {"persona": {"name": "A", "reasoning_style": "careful", "humor_style": "dry"}},
        "public_communication_policy": {"must_not_reveal": ["role"]},
    }


def test_budget_prunes_complete_low_value_items_and_keeps_invariants() -> None:
    manager = ContextTokenBudgetManager()
    original = _payload()
    fitted = manager.fit(original, input_token_budget=1800, fixed_parts=("system prompt",))
    context = fitted["decision_context"]
    assert context["identity"]["role"] == "seer"
    assert context["confirmed_private_facts"] == original["decision_context"]["confirmed_private_facts"]
    assert fitted["action_options"][0]["option_id"] == "talk"
    assert context["public_timeline"][-1]["kind"] == "player_death"
    assert fitted["context_manifest"]["included"]["public_phase_summaries"] == len(context["public_phase_summaries"])
    report = fitted["context_manifest"]["context_budget"]
    assert report["original_estimated_input_tokens"] > report["estimated_input_tokens"]
    assert report["pruned_counts"]
    assert report["estimated_input_tokens"] <= 1800
    assert ContextTokenBudgetManager.estimate(fitted, fixed_parts=("system prompt",)) <= 1800


def test_budget_does_not_mutate_original_payload() -> None:
    manager = ContextTokenBudgetManager()
    original = _payload()
    manager.fit(original, input_token_budget=1800)
    assert len(original["decision_context"]["public_timeline"]) == 13
    assert "context_budget" not in original["context_manifest"]


def test_budget_reports_impossible_mandatory_context() -> None:
    with pytest.raises(ContextBudgetExceeded):
        ContextTokenBudgetManager().fit(_payload(), input_token_budget=20)


@pytest.mark.parametrize("field", ["public_claims", "public_timeline"])
def test_budget_retains_projected_checks_and_deaths_before_ordinary_opinions(field):
    from backend.domains.werewolf.context import _public_claims
    from backend.domains.werewolf.context import _public_event

    if field == "public_claims":
        evidence, opinion = _public_claims(
            {
                "recent_claims": [
                    {"kind": "check_claim", "event_seq": 4, "speaker_id": "p1", "evidence_text": "我查了二号。"},
                    {"kind": "stance", "event_seq": 5, "speaker_id": "p2"},
                ]
            },
            {},
            2,
        )
        assert evidence["epistemic_status"] == "speaker_claim_not_actor_fact"
    else:
        evidence = _public_event(
            {"type": "PLAYER_DIED", "seq": 4, "payload": {"player_id": "p1", "reason": "公开出局记录" * 10}}, {}
        )
        opinion = _public_event({"type": "CHAT_MESSAGE", "seq": 5, "payload": {"speech": "嗯"}}, {})
    manager = ContextTokenBudgetManager()
    payload = {"decision_context": {field: [evidence, opinion]}}
    budget = manager.estimate(payload) + manager.MANIFEST_RESERVE_TOKENS - 1
    assert manager.fit(payload, input_token_budget=budget)["decision_context"][field] == [evidence]


@pytest.mark.parametrize("prior", [None, {"seq": 3}])
def test_discussion_retains_only_recent_claims_outside_current_quotes(prior):
    from backend.domains.werewolf.context import _public_claims
    from backend.domains.werewolf.context import focus_discussion_context

    claims = _public_claims({"recent_claims": [{"event_seq": seq, "kind": "stance"} for seq in range(1, 6)]}, {}, 5)
    context = {
        "current_task": {"discussion": {"speeches": [{"seq": 5}], "prior_reply": prior}},
        "public_timeline": [],
        "public_claims": claims,
        "inferences": [],
        "agent_state": {"social_reads": []},
        "situation": {"decision_kind": "werewolf.talk"},
    }
    focus_discussion_context(context, {})
    assert [c["seq"] for c in context["public_claims"]] == ([2, 4] if prior else [3, 4])
