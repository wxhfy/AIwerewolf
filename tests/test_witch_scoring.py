"""Credit only effective night saves and confirmed kills at the time of the action."""

import pytest

from backend.engine.game import WerewolfGame
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.models import Role
from backend.eval.review import MetricsCalculator
from backend.eval.review import ReviewReportBuilder
from tests.test_track_b_night_replay import _attack
from tests.test_track_b_night_replay import _event
from tests.test_track_b_night_replay import _night


@pytest.mark.parametrize("guard,poison", [(True, False), (False, True), (True, True), (False, False)])
@pytest.mark.parametrize("later_turn", [False, True])
def test_save_requires_survival_and_impact_requires_later_contribution(guard, poison, later_turn):
    state = _night()
    if guard:
        _event(state, actor_id="1", action_type="guard", target_id="3")
        state.night_actions.guard_target_id = "3"
    _attack(state)
    state.night_actions.wolf_target_id = "3"
    _event(state, actor_id="3", action_type="divine", target_id="5")
    _event(state, actor_id="2", action_type="witch_save", target_id="3")
    state.night_actions.witch_save = True
    if poison:
        _event(state, actor_id="2", action_type="witch_poison", target_id="3")
        state.night_actions.witch_poison_target_id = "3"
    game = WerewolfGame(players=state.players, seed=1)
    game.state = state
    game._night_resolve()
    survived = state.player("3").alive
    assert survived == (not guard and not poison)
    if later_turn:
        _event(state, EventType.CHAT_MESSAGE, actor_id="3", speech="我验到了狼。")
        state.events[-1].phase = Phase.DAY_SPEECH if survived else Phase.DAY_LAST_WORDS
        if survived:
            game._kill("3", "vote")
    metrics = MetricsCalculator().compute(state)
    witch = next(s for s in metrics.player_scores if s.player_id == "2")
    assert witch.skill_score == pytest.approx((float(survived) + (0 if poison else 0.55)) / 2)
    assert ("解药成功保住了好人阵营人数。" in witch.highlights) == survived
    assert any(b.bonus_type == "key_role_save" for b in metrics.metadata["review_bonuses"]) == (survived and later_turn)
    report = ReviewReportBuilder().build(state, metrics)
    assert any("关键救人" in t.title for t in report.turning_points) == (survived and later_turn)


@pytest.mark.parametrize("kill", ["poison", "hunter"])
@pytest.mark.parametrize("other_dead_first", [True, False])
def test_final_wolf_bonus_requires_an_actual_last_wolf_kill(kill, other_dead_first):
    state = _night()
    if other_dead_first:
        _event(state, EventType.PLAYER_DIED, day=1, player_id="6", reason="vote")
    if kill == "poison":
        _event(state, actor_id="2", action_type="witch_poison", target_id="5")
    _event(state, EventType.PLAYER_DIED, player_id="5", reason=kill)
    if kill == "hunter":
        state.player("4").role = Role.HUNTER
        _event(state, EventType.HUNTER_SHOT, hunter_id="4", target_id="5")
    if not other_dead_first:
        _event(state, EventType.PLAYER_DIED, player_id="6", reason="vote")
    bonuses = MetricsCalculator().compute(state).metadata["review_bonuses"]
    assert any(b.bonus_type in {"last_wolf_poison", "final_wolf_shot"} for b in bonuses) == other_dead_first


def test_wolf_poison_target_without_matching_death_is_not_a_success():
    state = _night()
    _event(state, EventType.PLAYER_DIED, day=1, player_id="6", reason="vote")
    _event(state, actor_id="2", action_type="witch_poison", target_id="5")
    _event(state, EventType.PLAYER_DIED, player_id="5", reason="vote")
    metrics = MetricsCalculator().compute(state)
    witch = next(s for s in metrics.player_scores if s.player_id == "2")
    assert "毒药成功命中狼人。" not in witch.highlights
    assert not any(b.bonus_type == "last_wolf_poison" for b in metrics.metadata["review_bonuses"])


@pytest.mark.parametrize("reason", ["milk_through", "wolf", "poison", None])
def test_extra_poison_penalty_requires_an_actual_additional_death(reason):
    from backend.engine.models import Alignment

    state = _night()
    state.winner = Alignment.WOLF
    _attack(state)
    if reason == "milk_through":
        _event(state, actor_id="1", action_type="guard", target_id="3")
    if reason in {"milk_through", "poison"}:
        _event(state, actor_id="2", action_type="witch_save", target_id="3")
    _event(state, actor_id="2", action_type="witch_poison", target_id="3")
    if reason:
        _event(state, EventType.PLAYER_DIED, player_id="3", reason=reason)
    metrics = MetricsCalculator().compute(state)
    witch = next(s for s in metrics.player_scores if s.player_id == "2")
    assert witch.mistake_penalty == 0.32
    assert witch.review_penalty == (1 if reason == "poison" else 0)
    assert not any("collapse" in b.reason for b in metrics.metadata["review_bonuses"])
