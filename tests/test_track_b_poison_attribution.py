"""Do not infer the cause of death or the source ID from a poison action alone."""

from dataclasses import replace

import pytest

from backend.engine.models import EventType
from backend.eval.review import CounterfactualAnalyzer
from backend.eval.review import MetricsCalculator
from backend.eval.review import ReviewReportBuilder
from tests.test_track_b_night_replay import _attack
from tests.test_track_b_night_replay import _event
from tests.test_track_b_night_replay import _night


def _example(reason):
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="3" if reason == "milk_through" else "4")
    _attack(state)
    if reason != "wolf":
        _event(state, actor_id="2", action_type="witch_save", target_id="3")
    _event(state, actor_id="2", action_type="witch_poison", target_id="3")
    if reason:
        _event(state, EventType.PLAYER_DIED, player_id="3", reason=reason)
        state.events[-1].visibility = "public"
    else:
        _event(state, EventType.PLAYER_DIED, player_id="4", reason="poison")
        _event(state, EventType.PLAYER_DIED, day=3, player_id="3", reason="poison")
    reports = MetricsCalculator().compute(state).metadata["bad_case_reports"]
    (issue,) = [r for r in reports if r.actor_id == "2" and r.mistake_type == "ability"]
    return state, issue


@pytest.mark.parametrize(
    "reason,label", [("poison", "死于中毒"), ("milk_through", "同守同救"), ("wolf", "死于狼刀"), (None, "使用了毒药")]
)
def test_poison_report_distinguishes_action_and_confirmed_death(reason, label):
    state, issue = _example(reason)
    text = ReviewReportBuilder()._game_specific_suggestion(issue)
    assert label in text
    assert "毒杀" not in text
    assert ("同一人" in text) == (reason != "wolf")
    assert issue.evidence_event_ids == [
        e.id
        for e in state.events
        if e.payload.get("action_type") in {"witch_save", "witch_poison"}
        or (reason and e.type == EventType.PLAYER_DIED)
    ]
    assert issue.evidence_refs[0].public_or_private == "private"
    assert issue.evidence_refs[0].target_id == "3"
    assert issue.visibility_scope == "postgame_only"
    assert not issue.safety_flags.safe_for_in_game_retrieval
    cases = CounterfactualAnalyzer()._skill_cases(state, [issue])
    assert bool(cases) == (reason == "poison")


def test_counterfactual_links_to_report_id_and_only_claims_the_next_morning():
    state, issue = _example("poison")
    issue = replace(issue, id="existing-report")
    (case,) = CounterfactualAnalyzer()._skill_cases(state, [issue])
    assert case.source_bad_case_id == issue.id
    assert "extra vote" not in case.expected_effect
    assert "天亮" in ReviewReportBuilder()._zh_text(case.alternative_decision)


def test_no_invented_source_when_legacy_or_ambiguous():
    state, issue = _example("poison")
    for rows in ([replace(issue, id="")], [issue, replace(issue, id="second")]):
        (case,) = CounterfactualAnalyzer()._skill_cases(state, rows)
        assert case.source_bad_case_id is None
