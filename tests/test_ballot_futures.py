"""After real commits, forecast locally from the information available at that ballot only."""

import json
from copy import deepcopy

import pytest

from scripts.experiments import track_b_model_pair as bench
from scripts.experiments import track_c_learned as learned
from tests.test_track_b_model_pair import options
from tests.test_track_c_learned import snapshot


def test_tested_branch_is_a_matched_experiment_not_a_vote_or_a_service_call(tmp_path, monkeypatch):
    from scripts.experiments.ballot_futures import BallotStudy

    played = []
    original = BallotStudy.play

    def capture(game):
        result = original(game)
        played.append((game, deepcopy(result.snapshot(show_private=True))))
        return result

    monkeypatch.setattr(BallotStudy, "play", capture)
    report = learned.run(options(tmp_path, players=9), *snapshot())
    assert len(played) == 2
    for (game, before), recorded in zip(played, report["games"], strict=True):
        assert game.state.snapshot(show_private=True) == before
        assert recorded["ballot_futures"] == game.futures()
        assert not any(
            key in json.dumps(recorded["ballot_futures"]) for key in ("speech", "target_id", "reasoning", "private")
        )
        cases = recorded["ballot_futures"]["cases"]
        assert cases
        for case in cases:
            assert case["to"] not in {case["from"], case["voter"]}
            assert case["runs"] == sum(case["outcomes"].values()) == 3
            assert case["days_forward"] >= 0
            assert case["village_to_wolf"] + case["wolf_to_village"] <= 3
        # Future events in the real game must not be read by the continuation.
        game.state.events.clear()
        assert game.futures() == recorded["ballot_futures"]
        day, pk = next(iter(game.ballots))
        point = game.ballots[day, pk]
        voter = next(iter(point.votes))
        with pytest.raises(ValueError):
            game.compare(day, pk, voter, voter)
        with pytest.raises(ValueError):
            game.compare(day, pk, voter, point.votes[voter])
        assert not point.decision_records


def test_fixed_opponent_evaluation_also_tracks_nights_and_never_reuses_a_real_result(tmp_path):
    games = [bench._game(options(tmp_path, players=9), seed, "village") for seed in range(11, 15)]
    cases = [case for g in games for case in g["ballot_futures"]["cases"]]
    assert any(c["days_forward"] >= 2 for c in cases)
    assert any(c["changed_exile"] for c in cases)
    assert any(c["later_attack_changes"] for c in cases)
