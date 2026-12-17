from dataclasses import asdict
from types import SimpleNamespace

import pytest

from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.eval.review import CounterfactualAnalyzer
from backend.eval.review import MetricsCalculator
from backend.eval.review import ReviewReportBuilder
from backend.eval.track_b import ReplayBundleBuilder
from backend.eval.track_b import TrackBValidator
from tests.test_track_b_night_replay import _attack
from tests.test_track_b_night_replay import _event
from tests.test_track_b_night_replay import _night
from tests.test_track_b_vote_replay import _exile
from tests.test_track_b_vote_replay import _log
from tests.test_track_b_vote_replay import _state
from tests.test_track_b_vote_replay import _votes


def _analyze(state, kind):
    cases = CounterfactualAnalyzer().analyze(
        state, SimpleNamespace(metadata={}), bad_cases=[], turning_points=[], review_bonuses=[]
    )
    return [c for c in cases if c.counterfactual_type == kind]


def test_runoff_picks_the_model_sheriff_instead_of_the_human_or_fallback():
    state = _state("1234567", wolf="1")
    _log(state, Phase.BADGE_TRANSFER, EventType.SYSTEM_MESSAGE, to_id="3")
    _votes(state, ["12", "21", "37", "41", "52", "61", "72"], sheriff="3")
    _votes(state, ["32", "41", "51", "62", "72"], pk=True, sheriff="3")
    state.events[-1].payload["agent_source"] = "human"
    state.player("7").is_ai = False
    state.events[-2].payload["agent_fallback"] = True
    _exile(state, "2")
    (case,) = _analyze(state, "vote")
    assert case.actor_id == "3"
    assert case.recomputed_outcome["original_tally"] == {"1": 2, "2": 3.5}
    assert case.recomputed_outcome["new_tally"] == {"1": 3.5, "2": 2}
    assert not TrackBValidator()._counterfactual_soundness(
        ReplayBundleBuilder().build(state), {"counterfactuals": [asdict(case)]}
    )


def test_survivor_and_final_day_exile_lasted_the_same_number_of_rounds():
    state = _state()
    _exile(state, "7")
    metrics = MetricsCalculator().compute(state)
    info = {row.player_name: row for row in metrics.role_metrics}
    assert info["玩家7"].survival_rounds == info["玩家5"].survival_rounds == state.day
    assert info["玩家5"].alive_at_end and not info["玩家7"].alive_at_end
    scores = {row.player_id: row for row in metrics.player_scores}
    assert "存活至对局结束。" in scores["5"].highlights
    assert "存活至对局结束。" not in scores["7"].highlights


@pytest.mark.parametrize("source", ["human", "fallback"])
def test_guard_replay_keeps_other_night_decisions_fixed(source):
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="4", agent_source="llm")
    _attack(state)
    state.events[1].payload["agent_source"] = source
    state.player("5").is_ai = source != "human"
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    (case,) = _analyze(state, "guard_target")
    assert case.actor_id == "1"
    assert state.events[1].id in case.evidence_event_ids
    state.events[0].payload["agent_fallback"] = True
    assert not _analyze(state, "guard_target")


@pytest.mark.parametrize("reason", ["milk_through", "poison", "vote"])
def test_guard_block_requires_target_to_survive_the_actual_night(reason):
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="3")
    _attack(state)
    game = WerewolfGame(players=state.players, seed=1)
    game.state = state
    state.night_actions.wolf_target_id = state.night_actions.guard_target_id = "3"
    if reason == "milk_through":
        _event(state, actor_id="2", action_type="witch_save", target_id="3")
        state.night_actions.witch_save = True
    if reason == "poison":
        _event(state, actor_id="2", action_type="witch_poison", target_id="3")
        state.night_actions.witch_poison_target_id = "3"
    game._night_resolve()
    if reason == "vote":
        assert state.player("3").alive
        game._kill("3", "vote")
    assert state.player("3").death_reason == reason
    metrics = MetricsCalculator().compute(state)
    guard = next(row for row in metrics.player_scores if row.player_id == "1")
    survived = reason == "vote"
    assert any(b.bonus_type == "guard_block_kill" for b in metrics.metadata["review_bonuses"]) == survived
    assert ("守卫成功挡下了一次狼刀。" in guard.highlights) == survived
    report = ReviewReportBuilder().build(state, metrics)
    assert any("守卫挡刀" in point.title for point in report.turning_points) == survived
