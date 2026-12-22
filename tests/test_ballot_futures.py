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


def test_policy_cross_uses_the_same_ballot_and_seed_without_inflating_triplicates(tmp_path):
    cases = [
        case
        for seed in (11, 12, 13, 14)
        for case in bench._game(options(tmp_path, players=9), seed, "village")["ballot_futures"]["cases"]
    ]
    assert any(case["reaction_study"]["tested"] for case in cases)
    for case in cases:
        baseline = case["paths"]
        study = case["reaction_study"]
        variants = study["variants"]
        assert set(variants) == {"wolf_pressure", "village_rescue", "both"}
        assert case["runs"] == len(baseline) == 3
        assert study["tested"] == any(v["active_pairs"] for v in variants.values())
        for variant in variants.values():
            paths = variant["paths"]
            assert variant["runs"] == sum(variant["outcomes"].values()) == len(paths) == 3
            assert [p["seed"] for p in paths] == [p["seed"] for p in baseline]
            assert variant["active_pairs"] == sum(bool(p["changed_arms"]) for p in paths)
            assert variant["changed_pairs"] == sum(
                p["outcome"] != base["outcome"] for p, base in zip(paths, baseline, strict=True)
            )
            for path, base in zip(paths, baseline, strict=True):
                assert path["changed_arms"] in {0, 1, 2}
                if not path["changed_arms"]:
                    assert path["outcome"] == base["outcome"]
        assert study["robust_reversal"] == (case["unanimous_reversal"] and not study["sensitive"] and study["tested"])


def test_night_responses_follow_committed_public_votes_not_hidden_roles_or_earlier_rounds():
    from backend.agent_harness.contracts import ActionOption
    from backend.engine.visibility import PlayerView
    from scripts.experiments.ballot_futures import _night_reaction

    def vote(actor, target, **overrides):
        return {
            "day": 2,
            "phase": "DAY_VOTE",
            "type": "VOTE_CAST",
            "visibility": "public",
            "payload": {"voter_id": actor, "target_id": target, "is_pk_vote": True},
            **overrides,
        }

    events = [
        vote("2", "1", day=1),
        vote("2", "1", phase="DAY_BADGE_ELECTION"),
        vote("2", "1", visibility="private"),
        vote("2", "1", payload={"voter_id": "2", "target_id": "1", "is_pk_vote": False}),
        vote("3", "1"),
        vote("4", "1"),  # no longer a legal choice
    ]
    view = PlayerView("1", 3, "NIGHT_WOLF_ACTION", {}, [], events, [], [{"id": "1"}], [])
    attacks = [ActionOption(f"attack:{pid}", "attack", {"target_id": pid}) for pid in ("2", "3")]
    for seed in range(8):
        assert _night_reaction(view, attacks, attacks[0], seed) == attacks[1]
    events.pop(-2)
    assert _night_reaction(view, attacks, attacks[1], 0) == attacks[1]

    hold = ActionOption("hold", "witch_hold")
    save = ActionOption("save", "witch_save", {"target_id": "1"})
    poison = ActionOption("poison", "witch_poison", {"target_id": "1"})
    witch = PlayerView("2", 3, "NIGHT_WITCH_ACTION", {}, [], events, [], [], [])
    assert _night_reaction(witch, [hold, save, poison], poison, 0) == save
    assert _night_reaction(witch, [hold, poison], poison, 0) == hold
    events.extend([vote("4", "1"), vote("3", "1")])
    assert _night_reaction(witch, [hold, poison], poison, 0) == poison


def test_guard_uses_one_live_first_person_report_and_honors_legal_options():
    from backend.agent_harness.contracts import ActionOption
    from backend.engine.visibility import PlayerView
    from scripts.experiments.ballot_futures import _night_reaction

    def report(actor, text):
        return {
            "day": 1,
            "type": "CHAT_MESSAGE",
            "visibility": "public",
            "payload": {"actor_id": actor, "speech": text},
        }

    events = [report("2", "我是预言家，第1夜我验了3号，是查杀。"), report("3", "听说我是预言家，2号查杀。")]
    players = [{"id": pid, "alive": True} for pid in ("2", "3")]
    view = PlayerView("1", 2, "NIGHT_GUARD_ACTION", {}, players, events, [], [], [])
    choices = [ActionOption(f"guard:{pid}", "guard", {"target_id": pid}) for pid in ("2", "3")]
    assert _night_reaction(view, choices, choices[1], 0) == choices[0]
    assert _night_reaction(view, choices[1:], choices[1], 0) == choices[1]
    events.append(report("3", "我跳预言家，查杀2号。"))
    assert _night_reaction(view, choices, choices[1], 0) == choices[1]


@pytest.mark.parametrize(
    "normal,alternative,changed,sensitive,robust",
    [
        ("wolf_to_wolf", "village_to_village", 2, False, False),
        ("wolf_to_wolf", "wolf_to_village", 1, True, False),
        ("wolf_to_village", "village_to_wolf", 2, True, False),
        ("wolf_to_village", "wolf_to_village", 0, False, False),
        ("wolf_to_village", "wolf_to_village", 1, False, True),
    ],
)
def test_winner_change_is_distinct_from_a_change_in_vote_effect(normal, alternative, changed, sensitive, robust):
    from scripts.experiments.ballot_futures import _reaction_study

    study = _reaction_study(
        [{"outcome": normal}] * 3,
        {"both": [{"outcome": alternative, "changed_arms": changed}] * 3},
    )
    assert study["sensitive"] is sensitive
    assert study["robust_reversal"] is robust
    assert study["variants"]["both"]["changed_pairs"] == (3 if normal != alternative else 0)
