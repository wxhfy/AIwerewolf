"""The rubric demonstration must run in CI without cached JSON or generated documentation."""

from dataclasses import replace

import pytest

from backend.eval.review import MetricsCalculator
from scripts import build_rubric_demo as demo
from tests.test_track_b_badcase_regression import build_badcase_001_fixture


@pytest.mark.parametrize("night", [1, 2, 3, None])
def test_guard_repeat_is_dated_at_second_consecutive_confirmed_action(night):
    game = build_badcase_001_fixture()
    first, second = [e for e in game.events if e.payload.get("action_type") == "guard"]
    if night is not None:
        game.events[game.events.index(second)] = replace(second, day=night)
    else:
        second.payload["ignored"] = True
    reports = MetricsCalculator().compute(game).metadata["bad_case_reports"]
    repeat = [r for r in reports if r.role == "Guard" and "consecutive" in r.description]
    if night == 2:
        assert len(repeat) == 1 and repeat[0].day == night
        assert repeat[0].evidence_event_ids == [first.id, second.id]
    else:
        assert not repeat


def test_controlled_fixture_counts_only_attached_replays_and_keeps_estimates_separate():
    cases = demo._build_demo_data(demo._load_game_states())
    assert len(cases) == 3
    demo._assign_global_ids(cases)
    summary = demo._build_summary_json(cases)
    group = summary["critical_decisions"]
    assert group["true_critical"] == group["with_counterfactual"] + group["missing_counterfactual"]
    assert group["recalculated"] + group["estimated_only"] == group["with_counterfactual"]
    assert group["missing_counterfactual"] == 0 and group["recalculated"] == 4 and group["estimated_only"] == 2
    markdown = demo._build_markdown_report(cases, summary)
    for entry in group["items"]:
        for code in entry["counterfactual_ids"]:
            assert code.startswith("CF-") and markdown.count(f"#### {code}:") == 1
        if entry["counterfactual_missing"]:
            assert not entry["counterfactual_ids"] and entry["counterfactual_missing_reason"]
    # Controlled counterfactuals never become production LLM evidence.
    assert not cases[0].published_doc.review_report["counterfactuals"]
    vote = next(cf for cf in cases[0].counterfactuals_for_display if cf["counterfactual_type"] == "vote")
    assert vote["recomputed_outcome"]["new_tally"]["P6"] == 4
    assert vote["recomputed_outcome"]["outcome_changed"] is False


def test_only_an_exact_source_identifier_can_link_a_case():
    bad = {"id": "abc", "player_name": "白狼", "mistake_type": "vote", "role": "Werewolf", "day": 1}
    decoy = {"source_bad_case_id": "白狼-1-vote", "original_decision": "白狼 vote", "counterfactual_type": "vote"}
    actual = {"source_bad_case_id": "abc", "counterfactual_type": "vote"}
    items, _ = demo._build_linked_critical_decisions([bad], [decoy, actual], "fixture")
    assert items[0]["_matched_cfs"] == [actual]


@pytest.mark.parametrize(
    "line", ["你们说的狼队会怎么投？", "我怀疑3号和5号是队友。", "昨晚刀口还不明确，我想听预言家的解释。"]
)
def test_public_speculation_does_not_count_as_a_private_admission(line):
    from tests.test_track_b_badcase_wolf_regression import build_badcase_002_fixture

    game = build_badcase_002_fixture()
    for event in game.events:
        if event.payload.get("actor_id") == "P1" and "speech" in event.payload:
            event.payload["speech"] = line
    assert not any(
        "private night-side" in r.description for r in MetricsCalculator().compute(game).metadata["bad_case_reports"]
    )


def test_private_admission_replay_estimates_no_winner_and_does_not_repeat_the_leak():
    cases = demo._build_demo_data(demo._load_game_states())
    demo._assign_global_ids(cases)
    cases = [v for v in cases[1].counterfactuals_for_display if v["counterfactual_type"] == "speech_strategy"]
    assert len(cases) == 1
    cf = cases[0]
    assert cf["effect_type"] == "estimated" and cf["visibility_scope"] == "postgame_only"
    assert cf["safe_for_track_c_learning"] is False
    assert cf["evidence_event_ids"] and "我们狼" not in str(cf)
    assert "胜负" in cf["expected_effect"] and "winner" not in cf.get("recomputed_outcome", {})


def test_guard_history_uses_same_evidence_for_scoring_and_replay():
    from types import SimpleNamespace

    game = build_badcase_001_fixture()
    first, second = [e for e in game.events if e.payload.get("action_type") == "guard"]
    scorer = MetricsCalculator()
    for last, expected in [
        (second, 0.5),
        (replace(second, day=3), 1),
        (first, 1),
        (replace(second, payload={**second.payload, "ignored": True}), 1),
    ]:
        assert scorer._guard_validity_score(SimpleNamespace(night_action_events=[last, first])) == expected


def test_unmatched_cases_keep_a_reason_instead_of_a_fake_reference(monkeypatch):
    monkeypatch.setattr(demo, "_fixture_replays", lambda *_: [])
    games = demo._build_demo_data(demo._load_game_states())
    demo._assign_global_ids(games)
    summary = demo._build_summary_json(games)
    group = summary["critical_decisions"]
    assert group["with_counterfactual"] == 0 and group["missing_counterfactual"] == group["true_critical"] > 0
    assert summary["rubric_alignment"]["counterfactual_review"] == "PARTIAL"
    assert all(
        not d["counterfactual_ids"] and (d["_ambiguous"] or d["counterfactual_missing_reason"]) for d in group["items"]
    )
