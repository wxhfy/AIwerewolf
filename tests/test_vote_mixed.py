from types import SimpleNamespace

import pytest

from backend.eval.review import CounterfactualAnalyzer
from tests.test_track_b_vote_replay import _sample


@pytest.mark.parametrize("excluded", ["human", "fallback", "heuristic"])
def test_mixed_match_prefers_valid_model_voter_before_picking_a_pivot(excluded):
    state = _sample()
    state.player("7").is_ai = excluded != "human"
    state.events[4].payload["agent_source"] = excluded
    analyzer = CounterfactualAnalyzer()
    metrics = SimpleNamespace(metadata={})
    args = {"bad_cases": [], "turning_points": [], "review_bonuses": []}
    cases = analyzer.analyze(state, metrics, **args)
    assert [c.actor_id for c in cases if c.counterfactual_type == "vote"] == ["5"]
    assert metrics.metadata["counterfactual_audit"]["status"] == "ready"
    state.events[2].payload["agent_fallback"] = True
    cases = analyzer.analyze(state, metrics, **args)
    assert not [c for c in cases if c.counterfactual_type == "vote"]
    assert metrics.metadata["counterfactual_audit"]["status"] == "missing_source"
    cases = analyzer.analyze(state, metrics, llm_only=False, **args)
    assert [c.actor_id for c in cases if c.counterfactual_type == "vote"] == ["7"]
