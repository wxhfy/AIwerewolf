"""Recorded exile rounds must agree with live game rules and the published report."""

from dataclasses import asdict

import pytest

from backend.engine.game import WerewolfGame
from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role
from backend.eval.game_replay import VoteSnapshot
from backend.eval.game_replay import extract_vote_snapshot
from backend.eval.game_replay import replay_vote_with_swap
from backend.eval.game_replay import resolve_vote
from backend.eval.review import CounterfactualAnalyzer
from backend.eval.review import MetricsCalculator
from backend.eval.track_b import ReplayBundleBuilder
from backend.eval.track_b import TrackBValidator


def _state(seats="25678", wolf="2"):
    players = [
        Player(
            str(s),
            int(s),
            f"玩家{s}",
            Role.WEREWOLF if s == wolf else Role.VILLAGER,
            Alignment.WOLF if s == wolf else Alignment.VILLAGE,
        )
        for s in seats
    ]
    return GameState("sample", Phase.GAME_END, 3, players)


def _log(state, phase, event_type, **payload):
    seq = len(state.events) + 1
    event = GameEvent(f"e{seq}", seq, 3, phase, event_type, "public", payload, seq=seq)
    state.events.append(event)
    return event


def _votes(state, pairs, *, pk=False, sheriff=None):
    for voter, target in pairs:
        _log(
            state,
            Phase.DAY_VOTE,
            EventType.VOTE_CAST,
            voter_id=voter,
            target_id=target,
            is_pk_vote=pk,
            vote_weight=1.5 if voter == sheriff else 1.0,
            agent_source="llm",
        )


def _exile(state, seat):
    _log(state, Phase.DAY_LAST_WORDS, EventType.PLAYER_DIED, player_id=seat, reason="vote")
    state.player(seat).alive = False


def _sample():
    state = _state()
    _log(state, Phase.DAY_BADGE_ELECTION, EventType.VOTE_CAST, voter_id="5", target_id="2")
    _votes(state, ["28", "58", "62", "78", "82"], sheriff="2")
    _exile(state, "8")
    return state


def _cases(state):
    return CounterfactualAnalyzer()._vote_cases(state, [], [])


def _check(state, target, wolf):
    state.player("5").role = Role.SEER
    event = _log(
        state,
        Phase.NIGHT_SEER_ACTION,
        EventType.PRIVATE_INFO,
        kind="seer_result",
        target_id=target,
        target_name=state.player(target).name,
        is_wolf=wolf,
    )
    event.visibility = "private"
    event.visible_to = ["5"]
    return event


def _vote_reports(state, actor):
    return [
        r
        for r in MetricsCalculator().detect_bad_cases(state)
        if r.player_name == state.player(actor).name and r.mistake_type == "vote"
    ]


def test_election_and_another_players_private_check_never_penalize_a_villager():
    state = _state()
    _check(state, "7", False)
    _log(state, Phase.DAY_BADGE_ELECTION, EventType.VOTE_CAST, voter_id="6", target_id="7")
    _votes(state, ["67", "62"])
    assert not _vote_reports(state, "6")
    score = next(s for s in MetricsCalculator().compute(state).player_scores if s.player_id == "6")
    assert score.vote_score == 0.5 and score.mistake_penalty == 0


def test_personal_check_must_precede_the_exile_vote_and_not_double_charge_it():
    state = _state()
    _votes(state, ["57"])
    _check(state, "7", False)
    _check(state, "2", True)
    assert not _vote_reports(state, "5")
    _votes(state, ["57"])
    reports = _vote_reports(state, "5")
    assert len(reports) == 1 and reports[0].evidence_event_ids == ["e2", "e4"]


def test_seer_missed_wolf_is_judged_at_ballot_time_and_only_for_legal_targets():
    state = _state()
    _check(state, "2", True)
    _votes(state, ["57"])
    _exile(state, "2")
    assert len(_vote_reports(state, "5")) == 1
    dead = _state()
    _check(dead, "2", True)
    _exile(dead, "2")
    _votes(dead, ["57"])
    assert not _vote_reports(dead, "5")
    pk = _state()
    _check(pk, "2", True)
    _votes(pk, ["52", "27", "76", "67", "86"])
    _votes(pk, ["57"], pk=True)
    assert not _vote_reports(pk, "5")


def test_decisive_vote_is_independent_of_submission_order_and_election():
    state = _state()
    _log(state, Phase.DAY_BADGE_ELECTION, EventType.VOTE_CAST, voter_id="5", target_id="2")
    _votes(state, ["28", "58", "62", "72", "82"])
    _exile(state, "2")

    def decisive():
        calc = MetricsCalculator()
        return {b.player_id for b in calc.bonus_detector._detect_key_vote_bonuses(state, {})}

    assert decisive() == {"6", "7", "8"}
    state.events[1:-1] = state.events[1:-1][::-1]
    assert decisive() == {"6", "7", "8"}


def test_a_seer_dying_before_their_next_turn_cannot_be_charged_for_staying_silent():
    state = _state()
    _log(state, Phase.DAY_SPEECH, EventType.CHAT_MESSAGE, actor_id="5", speech="我想听听大家的判断。")
    _log(state, Phase.NIGHT_SEER_ACTION, EventType.NIGHT_ACTION, actor_id="5", target_id="2", action_type="divine")
    _check(state, "2", True)
    _log(state, Phase.NIGHT_RESOLVE, EventType.PLAYER_DIED, player_id="5", reason="wolf")
    state.player("5").alive = False
    _votes(state, ["62"])
    _exile(state, "2")
    calc = MetricsCalculator()
    assert not calc.detect_bad_cases(state)
    ctx = calc._build_contexts(state)["5"]
    assert calc._seer_vote_influence(state, ctx) == 0
    analyzer = CounterfactualAnalyzer()
    assert not analyzer._info_release_cases(state, [], [])
    assert not analyzer._seer_target_cases(state, [])


def test_a_speech_before_check_or_mentioning_a_different_seat_is_not_a_release():
    state = _state()
    _log(state, Phase.DAY_SPEECH, EventType.CHAT_MESSAGE, actor_id="5", speech="2号是狼。")
    _check(state, "2", True)
    _log(state, Phase.DAY_SPEECH, EventType.CHAT_MESSAGE, actor_id="5", speech="我想等12号。")
    cases = MetricsCalculator().detect_bad_cases(state)
    assert len(cases) == 1 and cases[0].evidence_event_ids == ["e2", "e3"]
    assert CounterfactualAnalyzer()._info_release_cases(state, [], [])[0].evidence_event_ids == ["e2", "e3"]


def _pk_sample():
    state = _state("123456", wolf="1")
    _votes(state, ["12", "21", "31", "42", "53", "64"])
    _votes(state, ["31", "42", "52", "62"], pk=True)
    _exile(state, "2")
    return state


def test_exact_replay_separates_election_and_uses_badge_without_self_vote():
    state = _sample()
    snapshot = extract_vote_snapshot(state.events, 3)
    assert snapshot.votes == [("2", "8"), ("5", "8"), ("6", "2"), ("7", "8"), ("8", "2")]
    assert replay_vote_with_swap(snapshot, "7", "2") == ("8", "2")
    assert replay_vote_with_swap(snapshot, "2", "5") == ("8", None)
    (case,) = _cases(state)
    result = case.recomputed_outcome
    assert case.actor_id == result["voter_id"] in ("5", "7")
    assert result["new_target_id"] == result["new_exile"] == "2"
    assert result["original_tally"] == {"2": 2, "8": 3.5}
    assert result["new_tally"] == {"2": 3, "8": 2.5}
    assert case.evidence_event_ids[0] in {"e3", "e5"}
    assert sorted(case.evidence_event_ids) == ["e2", "e3", "e4", "e5", "e6"]


def test_live_vote_matches_replay_for_every_legal_single_swap():
    state = _sample()
    state.badge.holder_id = "2"
    game = WerewolfGame.__new__(WerewolfGame)
    game.state = state
    snapshot = extract_vote_snapshot(state.events, 3)
    for voter, _ in snapshot.votes:
        for player in state.players:
            if player.id == voter:
                continue
            simulated = dict(snapshot.votes)
            simulated[voter] = player.id
            winners = game._top_targets(simulated, weighted=True)
            expected = winners[0] if len(winners) == 1 else None
            assert replay_vote_with_swap(snapshot, voter, player.id) == ("8", expected)


@pytest.mark.parametrize("voter,target", [("2", "2"), ("3", "2"), ("5", "3")])
def test_rejects_self_vote_unknown_voter_and_unavailable_target(voter, target):
    state = _sample()
    snapshot = extract_vote_snapshot(state.events, 3, roles={p.id: p.role.value for p in state.players})
    with pytest.raises(ValueError):
        replay_vote_with_swap(snapshot, voter, target)


def test_pk_only_counts_runoff_and_second_tie_eliminates_nobody():
    state = _pk_sample()
    snapshot = extract_vote_snapshot(state.events, 3)
    assert snapshot.votes == [("3", "1"), ("4", "2"), ("5", "2"), ("6", "2")]
    assert replay_vote_with_swap(snapshot, "6", "1") == ("2", None)
    with pytest.raises(ValueError):
        replay_vote_with_swap(snapshot, "6", "3")
    (case,) = _cases(state)
    result = case.recomputed_outcome
    assert result["original_tally"] == {"1": 1, "2": 3}
    assert result["new_tally"] == {"1": 2, "2": 2}
    assert result["new_exile"] is None and result["resolution"] == "no_exile"
    assert set(case.evidence_event_ids) == {"e7", "e8", "e9", "e10"}
    assert not TrackBValidator()._counterfactual_soundness(
        ReplayBundleBuilder().build(state), {"counterfactuals": [asdict(case)]}
    )


def test_first_tie_requires_pk_not_lexical_exile():
    assert resolve_vote(VoteSnapshot(3, [("1", "2"), ("2", "1")])) is None
    state = _state("123456", wolf="1")
    _votes(state, ["12", "21", "31", "42", "52", "62"])
    _exile(state, "2")
    (case,) = _cases(state)
    assert case.recomputed_outcome["resolution"] == "pk_required"
    assert case.recomputed_outcome["new_exile"] is None


def test_unrevealed_idiot_survives_first_exile():
    state = _sample()
    state.player("2").role = Role.IDIOT
    state.player("2").alignment = Alignment.VILLAGE
    state.player("8").role = Role.WEREWOLF
    state.player("8").alignment = Alignment.WOLF
    (case,) = _cases(state)
    assert case.recomputed_outcome["resolution"] == "idiot_revealed"
    assert case.recomputed_outcome["new_exile"] is None


@pytest.mark.parametrize("defect", ["missing", "duplicate", "self", "exile", "weight", "pk", "dead"])
def test_never_publish_exact_case_from_inconsistent_evidence(defect):
    state = _sample()
    if defect == "missing":
        state.events.pop(2)
    elif defect == "duplicate":
        state.events[2].payload["voter_id"] = "7"
    elif defect == "self":
        state.events[2].payload["target_id"] = "5"
    elif defect == "exile":
        state.events[-1].payload["player_id"] = "5"
    elif defect == "weight":
        state.events[1].payload["vote_weight"] = 1.25
    elif defect == "pk":
        state.events[2].payload["is_pk_vote"] = True
    elif defect == "dead":
        state.events[0].type = EventType.PLAYER_DIED
        state.events[0].payload = {"player_id": "2", "reason": "wolf"}
    assert _cases(state) == []


@pytest.mark.parametrize("defect", ["new_tally", "missing", "self", "actor", "evidence", "exile"])
def test_track_b_recomputes_instead_of_trusting_declared_exact_result(defect):
    state = _sample()
    bundle = ReplayBundleBuilder().build(state)
    (case,) = _cases(state)
    item = asdict(case)
    report = {"counterfactuals": [item]}
    assert not TrackBValidator()._counterfactual_soundness(bundle, report)
    if defect == "new_tally":
        item["recomputed_outcome"]["new_tally"] = {"2": 3, "8": 2}
    elif defect == "missing":
        item["recomputed_outcome"] = {"tally_unchanged": True}
    elif defect == "self":
        item["recomputed_outcome"]["new_target_id"] = item["actor_id"]
    elif defect == "actor":
        item["actor_id"] = "2"
    elif defect == "evidence":
        item["evidence_event_ids"][-1] = "e1"
    elif defect == "exile":
        item["recomputed_outcome"]["new_exile"] = "8"
    assert any(issue.blocking for issue in TrackBValidator()._counterfactual_soundness(bundle, report))


def test_legacy_weights_require_consistent_sheriff_history_or_complete_unweighted_round():
    state = _sample()
    for vote in state.events[1:-1]:
        del vote.payload["vote_weight"]
    assert not _cases(state)  # An election ballot cannot prove who won.
    state.events[0].type = EventType.SYSTEM_MESSAGE
    state.events[0].payload = {"notice": "sheriff", "player_id": "2"}
    (case,) = _cases(state)
    assert case.recomputed_outcome["original_tally"] == {"2": 2, "8": 3.5}
    state.events[1].payload["vote_weight"] = 1.0
    assert not _cases(state)


def test_partial_weights_without_badge_notice_are_not_assumed():
    state = _sample()
    del state.events[1].payload["vote_weight"]
    assert not _cases(state)


def test_revealed_idiot_cannot_vote_but_can_be_exiled_later():
    state = _state()
    state.player("2").role = Role.IDIOT
    state.player("2").alignment = Alignment.VILLAGE
    state.player("8").role = Role.WEREWOLF
    state.player("8").alignment = Alignment.WOLF
    _log(state, Phase.DAY_RESOLVE, EventType.SYSTEM_MESSAGE, notice="idiot", player_id="2").day = 2
    _votes(state, ["58", "62", "78", "82"], sheriff="5")
    _exile(state, "8")
    (case,) = _cases(state)
    assert case.recomputed_outcome["resolution"] == "exile"
    assert case.recomputed_outcome["new_exile"] == "2"
    assert case.safe_for_track_c_learning is False


def test_evidence_repair_restores_complete_runoff_only():
    from backend.eval.track_b import ReviewRepairLoop

    state = _pk_sample()
    (case,) = _cases(state)
    item = asdict(case)
    item["evidence_event_ids"] = []
    bundle = ReplayBundleBuilder().build(state)
    report = ReviewRepairLoop()._repair_evidence({"counterfactuals": [item]}, bundle)
    assert report["counterfactuals"][0]["evidence_event_ids"] == case.evidence_event_ids
    assert not TrackBValidator()._counterfactual_soundness(bundle, report)


def test_legacy_strategy_export_skips_postgame_only_vote_cases():
    from types import SimpleNamespace

    from backend.eval.review import StrategyKnowledgeExtractor

    state = _sample()
    report = SimpleNamespace(game_id=state.id, counterfactuals=_cases(state))
    assert report.counterfactuals
    assert not StrategyKnowledgeExtractor()._from_counterfactuals(report, {player.name for player in state.players})


def test_wolf_vote_split_only_uses_decisive_round():
    state = _pk_sample()
    state.player("4").role = Role.WEREWOLF
    state.player("4").alignment = Alignment.WOLF
    # 1 is ineligible to vote in PK. Its first-round ballot must not count.
    state.events[3].payload["target_id"] = "1"
    state.events[2].payload["target_id"] = "2"
    state.events[7].payload["target_id"] = "1"
    state.events[6].payload["target_id"] = "2"
    cases = CounterfactualAnalyzer()._coordination_cases(state, [], [])
    assert not [c for c in cases if c.recomputed_outcome.get("wolf_split")]


def test_wolf_split_does_not_claim_a_flip_when_sheriff_holds_majority():
    state = _state("12345", wolf="1")
    state.player("2").role = Role.WEREWOLF
    state.player("2").alignment = Alignment.WOLF
    _votes(state, ["13", "24", "34", "45", "54"], sheriff="5")
    _exile(state, "4")
    cases = CounterfactualAnalyzer()._coordination_cases(state, [], [])
    (case,) = [c for c in cases if c.recomputed_outcome.get("wolf_split")]
    assert case.evidence_event_ids == ["e1", "e2", "e3", "e4", "e5"]
    assert case.recomputed_outcome["would_flip"] is False
    assert not case.safe_for_track_c_learning


def _wolf_day_then_night():
    state = _state("123456", wolf="1")
    state.player("2").role = Role.WEREWOLF
    state.player("2").alignment = Alignment.WOLF
    _votes(state, ["13", "23", "34", "45", "54", "64"])
    _exile(state, "4")
    state.day = 4
    return state


def test_wolf_night_proposal_is_not_a_kill_or_explained_by_future_votes():
    state = _wolf_day_then_night()
    proposal = _log(
        state, Phase.NIGHT_WOLF_ACTION, EventType.NIGHT_ACTION, action_type="attack", actor_id="1", target_id="5"
    )
    proposal.seq = 0
    cases = CounterfactualAnalyzer()._coordination_cases(state, [], [])
    assert not [c for c in cases if c.recomputed_outcome.get("kill_vote_misalignment")]


def test_wolf_night_uses_final_attack_target_and_previous_day_only():
    state = _wolf_day_then_night()
    tally = _log(
        state,
        Phase.NIGHT_WOLF_ACTION,
        EventType.PRIVATE_INFO,
        kind="wolf_attack_tally",
        target_id="5",
        votes={"1": "5", "2": "5"},
    )
    tally.day = 4
    cases = CounterfactualAnalyzer()._coordination_cases(state, [], [])
    (case,) = [c for c in cases if c.recomputed_outcome.get("kill_vote_misalignment")]
    assert case.day == 4 and case.evidence_event_ids == [tally.id, "e1", "e2"]
    assert not case.safe_for_track_c_learning and case.visibility_scope == "postgame_only"
    assert "击杀" not in case.original_decision  # witch/guard may still save the target
    tally.payload.update(target_id="3", votes={"1": "3", "2": "3"})
    cases = CounterfactualAnalyzer()._coordination_cases(state, [], [])
    assert not [c for c in cases if c.recomputed_outcome.get("kill_vote_misalignment")]
