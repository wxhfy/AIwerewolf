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


def test_paired_path_summary_distinguishes_one_sided_nights_from_target_changes():
    from scripts.experiments.ballot_futures import _path_effect

    original = ("village", 2, {1: "5", 2: "4", 3: "3"}, {2: "1", 3: "2"})
    alternative = ("wolf", 1, {1: "6", 2: "3"}, {2: "1"})
    changes = _path_effect(1, original, alternative)
    assert changes["shared_nights"] == 1
    assert changes["one_sided_nights"] == 1
    assert not changes["later_attack_changes"]
    assert changes["changed_exile"] and changes["later_exile_changes"]
    assert changes["days_forward"] == 2
    assert changes["outcome"] == "village_to_wolf"
    shorter = ("wolf", 0, {1: "5"}, {})
    assert not _path_effect(1, original, shorter)["later_exile_changes"]


def test_path_stability_requires_agreement_across_all_seeds(tmp_path):
    sample = bench._game(options(tmp_path, players=9), 11, "village")
    for case in sample["ballot_futures"]["cases"]:
        paths = case["paths"]
        assert len(paths) == case["runs"] == len({row["seed"] for row in paths})
        assert all(row["shared_nights"] >= row["later_attack_changes"] for row in paths)
        assert sum(row["later_exile_changes"] for row in paths) == case["later_exile_changes"]
        assert case["stable_pair"] == (len({row["outcome"] for row in paths}) == 1)
        assert case["unanimous_reversal"] == (max(case["village_to_wolf"], case["wolf_to_village"]) == case["runs"])
