"""A published night alternative must be legal and match the original resolution."""

import pytest

from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role
from backend.eval.game_replay import NightActionsSnapshot
from backend.eval.game_replay import extract_night_snapshot
from backend.eval.game_replay import resolve_night
from backend.eval.review import CounterfactualAnalyzer


def _night():
    roles = [Role.GUARD, Role.WITCH, Role.SEER, Role.VILLAGER, Role.WEREWOLF, Role.WEREWOLF]
    players = [
        Player(str(i), i, f"玩家{i}", role, Alignment.WOLF if role == Role.WEREWOLF else Alignment.VILLAGE)
        for i, role in enumerate(roles, 1)
    ]
    return GameState("night", Phase.GAME_END, 2, players)


def _event(state, event_type=EventType.NIGHT_ACTION, day=2, **payload):
    n = len(state.events) + 1
    state.events.append(GameEvent(f"n{n}", n, day, Phase.NIGHT_RESOLVE, event_type, "private", payload, seq=n))


def _attack(state):
    _event(state, actor_id="5", action_type="attack", target_id="3")
    _event(state, actor_id="6", action_type="attack", target_id="4")
    _event(state, EventType.PRIVATE_INFO, kind="wolf_attack_tally", target_id="3")


@pytest.mark.parametrize(
    "guard,save,reason", [("3", True, "milk_through"), ("4", True, None), ("3", False, None), ("4", False, "wolf")]
)
def test_guard_and_heal_resolution(guard, save, reason):
    result = resolve_night(NightActionsSnapshot(2, "3", guard, save))
    assert result.deaths == ([{"player_id": "3", "reason": reason}] if reason else [])


def test_tally_overrides_proposals_and_poison_cannot_undo_double_protection_death():
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="3")
    _attack(state)
    _event(state, actor_id="2", action_type="witch_save", target_id="3")
    _event(state, actor_id="2", action_type="witch_poison", target_id="3")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="milk_through")
    snap = extract_night_snapshot(state.events, 2, state.player)
    assert snap.wolf_target_id == "3"
    assert resolve_night(snap).deaths == [{"player_id": "3", "reason": "milk_through"}]
    assert not CounterfactualAnalyzer()._skill_cases(state, [])


def test_guard_replays_changed_target_and_preserves_unrelated_poison():
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="4")
    _attack(state)
    _event(state, actor_id="2", action_type="witch_poison", target_id="4")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    _event(state, EventType.PLAYER_DIED, player_id="4", reason="poison")
    (case,) = CounterfactualAnalyzer()._guard_cases(state, [])
    result = case.recomputed_outcome
    poison = {"player_id": "4", "reason": "poison"}
    assert result["original_deaths"] == [{"player_id": "3", "reason": "wolf"}, poison]
    assert result["counterfactual_deaths"] == [poison]
    assert result["outcome_changed"]
    assert "n4" in case.evidence_event_ids


@pytest.mark.parametrize("guard", [True, False])
def test_no_guard_suggestion_for_repeated_target_or_absent_guard(guard):
    state = _night()
    if guard:
        _event(state, day=1, actor_id="1", action_type="guard", target_id="3")
        _event(state, actor_id="1", action_type="guard", target_id="4")
    _attack(state)
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    assert not CounterfactualAnalyzer()._guard_cases(state, [])


@pytest.mark.parametrize("available", [True, False])
def test_save_requires_remaining_antidote_and_actual_witch_turn(available):
    state = _night()
    if not available:
        _event(state, day=1, actor_id="2", action_type="witch_save", target_id="4")
    _event(state, actor_id="5", action_type="attack", target_id="3")
    _event(state, actor_id="2", action_type="skip")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    assert bool(CounterfactualAnalyzer()._skill_cases(state, [])) == available
    state.events = [e for e in state.events if e.payload.get("action_type") != "skip"]
    assert not CounterfactualAnalyzer()._skill_cases(state, [])


def test_do_not_guess_split_without_tally_or_replay_mismatched_death():
    state = _night()
    _event(state, actor_id="1", action_type="guard", target_id="4")
    _attack(state)
    tally = state.events.pop()
    assert extract_night_snapshot(state.events, 2, state.player) is None
    state.events.append(tally)
    _event(state, EventType.PLAYER_DIED, player_id="4", reason="wolf")
    assert not CounterfactualAnalyzer()._guard_cases(state, [])


def test_poison_alone_stays_replayable_and_cannot_save_wolf_kill():
    state = _night()
    _event(state, actor_id="2", action_type="witch_poison", target_id="3")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="poison")
    (case,) = CounterfactualAnalyzer()._skill_cases(state, [])
    assert case.recomputed_outcome["cf_deaths"] == []
    state.events.pop()
    _event(state, actor_id="5", action_type="attack", target_id="3")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    assert not CounterfactualAnalyzer()._skill_cases(state, [])


@pytest.mark.parametrize("save_day,expected", [(None, False), (1, False), (3, True)])
def test_exhausted_antidote_needs_a_later_use_to_allow_an_earlier_save(save_day, expected):
    state = _night()
    state.day = 3
    state.abilities.witch_heal_used = True
    if save_day is not None:
        _event(state, day=save_day, actor_id="2", action_type="witch_save", target_id="4")
    _attack(state)
    _event(state, actor_id="2", action_type="skip")
    _event(state, EventType.PLAYER_DIED, player_id="3", reason="wolf")
    assert bool(CounterfactualAnalyzer()._skill_cases(state, [])) is expected


def test_standard_witch_can_save_self_without_retracting_poison_on_another_player():
    state = _night()
    _event(state, actor_id="5", action_type="attack", target_id="2")
    _event(state, actor_id="2", action_type="witch_poison", target_id="6")
    _event(state, EventType.PLAYER_DIED, player_id="2", reason="wolf")
    _event(state, EventType.PLAYER_DIED, player_id="6", reason="poison")
    (case,) = CounterfactualAnalyzer()._skill_cases(state, [])
    assert case.recomputed_outcome["cf_deaths"] == [{"player_id": "6", "reason": "poison"}]
