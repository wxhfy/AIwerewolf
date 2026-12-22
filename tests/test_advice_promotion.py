"""Offline cross-episode advice decisions. Never use a model, live service or source DB."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy

import pytest

from backend.engine.game import WerewolfGame
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from backend.eval.advice_shadow import _rates
from scripts.experiments import track_b_model_pair as paired
from scripts.experiments.track_c_duel import _digest


def _batch(start, *, pairs=10, players=9):
    header = {
        "baseline": "actor-v1",
        "candidate": f"advice-v2-{_digest('tips')}",
        "lessons": 2,
        "simulated": False,
        "conditions": {
            "provider": "siliconflow",
            "model": "Qwen/Qwen2.5-7B-Instruct",
            "revision": "test",
            "seed": start,
            "pairs": pairs,
            "context_tokens": 12000,
            "shadow_decisions": 2,
            "players": players,
            "fingerprint": _digest("code"),
        },
        "sources": {
            "source_games": 3,
            "source_lineups": 3,
            "held_out_lineups": pairs,
            "tips": 2,
            "source_models": ["test"],
            "source_fingerprint": _digest("data"),
        },
    }
    header["sources"]["held_out_fingerprint"] = _digest(
        [
            header["sources"]["source_fingerprint"],
            header["candidate"],
            [
                [s, [(p.seat, p.role.value) for p in build_players(get_role_configuration(players), seed=s)]]
                for s in range(start, start + pairs)
            ],
        ]
    )
    games = []
    for seed, camp in paired._schedule(header["conditions"]):
        roster = build_players(get_role_configuration(players), seed=seed)
        for actor in roster:
            actor.id = str(actor.seat)
        WerewolfGame(players=roster, seed=seed)
        roles = Counter(p.role.value for p in roster)
        role_scores = {}
        for role, n in roles.items():
            advised = (role == "Werewolf") == (camp == "wolf")
            role_scores[role] = {"players": n, "task": 71 if advised else 70, "process": 51 if advised else 50}
        check, role = ("kept_pledge", "Werewolf") if camp == "wolf" else ("checked_vote", "Seer")
        counts = _rates(
            Counter(
                opportunities=1,
                selected=1,
                calls=3,
                complete=1,
                stable=1,
                stable_changed=1,
                changed=1,
                directional=1,
                towards=1,
            )
        )
        cloud = {"requests": 3, "completed": 3, "truncated": 0, "unconfirmed": 0, "errors": {}}
        games.append(
            {
                "seed": seed,
                "camp": camp,
                "candidate_camp": camp,
                "winner": camp,
                "ending": "all_wolves_dead" if camp == "village" else "all_gods_dead",
                "lineup": _digest([(p.seat, p.role.value, p.name, p.persona) for p in roster]),
                "role_scores": role_scores,
                "score_version": "v5-action-evidence",
                "fallback_count": 0,
                "info_leak_count": 0,
                "invalid_action_count": 0,
                "model_decisions": 20,
                "decisions": 20,
                "candidate_decisions": 9,
                "tips_requested": 2,
                "tips_in_prompt": 2,
                "prompted_decisions_by_phase": {"DAY_VOTE": 2},
                "baseline_tips": 0,
                "cloud_calls": dict(
                    cloud,
                    requests=20,
                    completed=20,
                    decision_requests=20,
                    missing_receipts=0,
                    unmatched_receipts=0,
                    unattributed_completed=0,
                    by_stage=[{"stage": "initial", "completed": 20}],
                ),
                "advice_alignment": {check: {"prompted": {"aligned": 1, "contrary": 1, "eligible": 2}}},
                "advice_shadow": {
                    "totals": counts,
                    "by_check": {check: deepcopy(counts)},
                    "by_role": {role: deepcopy(counts)},
                    "arm_issues": {},
                    "issues_by_arm": {},
                    "excluded": {},
                    "cloud_calls": cloud,
                    "vote_futures": {
                        "cases": 1,
                        "reaction_tested": 1,
                        "reaction_sensitive": 0,
                        "runs": 3,
                        "changed_exile": 1,
                        "later_attack_changes": 0,
                        "favored_advice": 3,
                        "favored_control": 0,
                        "stable_favored_advice": 1,
                        "stable_favored_control": 0,
                        "same_winner": 0,
                        "unverified": 0,
                    },
                },
            }
        )
    return header, games


@pytest.fixture(scope="module")
def two_batches():
    return _batch(1301), _batch(1501)


def _write(folder, run):
    header, games = run
    folder.mkdir()
    paired._write(folder / "manifest.json", header)
    for game in games:
        paired._write(folder / f"{game['seed']}-{game['camp']}.json", {"run": _digest(header), "game": game})


def test_clean_trial_requires_independent_confirmation_and_never_publishes(tmp_path, two_batches):
    from scripts.experiments.track_c_review import review

    a, b = tmp_path / "first", tmp_path / "second"
    _write(a, two_batches[0])
    _write(b, two_batches[1])
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    first = review(a)
    assert first["status"] == "needs_more_trials" and first["ready_for_holdout"]
    assert first["reasons"] == ["holdout_required"]
    assert first["adoption_verified"] and not first["regression_completed"]
    result = review(a, b)
    assert result["status"] == "promoted" and result["recommended_version"] == two_batches[0][0]["candidate"]
    assert result["retained_version"] == "actor-v1"
    assert result["regression_completed"] and result["adoption_verified"]
    assert result["trial"]["direction"]["positive_seeds"] == 10
    assert result["holdout"]["roles"]["Seer"]["task_delta"] == 1
    assert result["holdout"]["roles"]["Werewolf"]["process_delta"] == 1
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.json")}


def test_missing_arm_or_corrupt_checkpoint_cannot_supply_a_full_regression(tmp_path, two_batches):
    from scripts.experiments.track_c_review import review

    a, b = tmp_path / "first", tmp_path / "second"
    _write(a, two_batches[0])
    _write(b, two_batches[1])
    bad = b / "1501-wolf.json"
    bad.write_text(bad.read_text().replace('"seed": 1501', '"seed": 1502'))
    with pytest.raises(ValueError, match="checksum"):
        review(a, b)
    bad.unlink()
    result = review(a, b)
    assert result["status"] == "needs_more_trials" and not result["regression_completed"]
    assert "missing_arms" in result["holdout"]["reasons"]
    assert result["holdout"]["summary"]["pairs"] == 9


@pytest.mark.parametrize(
    "key",
    [
        "provider",
        "model",
        "revision",
        "fingerprint",
        "context_tokens",
        "shadow_decisions",
        "source_fingerprint",
        "candidate",
        "lineup",
        "score_version",
        "same_seed",
        "duplicate_deck",
        "wrong_seed_roster",
    ],
)
def test_do_not_pool_incompatible_inputs(two_batches, key):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    header, games = holdout
    if key == "same_seed":
        holdout = deepcopy(trial)
    elif key == "duplicate_deck":
        trial = _batch(2474)
    elif key == "lineup":
        games[0][key] = _digest("another roster")
    elif key == "wrong_seed_roster":
        games[0]["lineup"] = games[1]["lineup"] = games[2]["lineup"]
    elif key == "score_version":
        games[0][key] = "obsolete"
    elif key == "candidate":
        header[key] = "advice-v2-" + _digest("unrelated")
    elif key == "source_fingerprint":
        header["sources"][key] = _digest("unrelated")
    else:
        before = header["conditions"][key]
        header["conditions"][key] = before + 1 if isinstance(before, int) else _digest("other")
    with pytest.raises(ValueError):
        assess(trial, holdout)


def _change(game, **updates):
    shadow = game["advice_shadow"]
    for row in (shadow["totals"], *shadow["by_role"].values(), *shadow["by_check"].values()):
        row.update(updates)
        row.update(_rates(Counter(row)))


@pytest.mark.parametrize(
    "mutation,expected,reason",
    [
        ("empty", "needs_more_trials", "missing_shadow"),
        ("unmatched", "needs_more_trials", "unverified_shadow"),
        ("extra_witch", "needs_more_trials", "unverified_model"),
        ("flat", "needs_more_trials", "direction_inconclusive"),
        ("small", "needs_more_trials", "direction_inconclusive"),
        ("harmful", "rolled_back", "direction_harm"),
        ("noise", "needs_more_trials", "shadow_noise"),
        ("no_benefit", "needs_more_trials", "local_impact_inconclusive"),
        ("fragile", "needs_more_trials", "local_impact_inconclusive"),
        ("unverified_source", "needs_more_trials", "unverified_sources"),
        ("unsafe", "rolled_back", "unsafe_game"),
        ("missing_receipt", "needs_more_trials", "unverified_model"),
        ("missing_shadow_receipt", "needs_more_trials", "unverified_shadow"),
        ("shadow_truncated", "needs_more_trials", "unverified_shadow"),
        ("missing_phase", "needs_more_trials", "missing_delivery"),
        ("wrong_phase", "needs_more_trials", "unverified_shadow"),
        ("split_noise", "needs_more_trials", "shadow_noise"),
        ("regression", "rolled_back", "role_degradation"),
        ("role_missing", "needs_more_trials", "missing_role_scores"),
        ("losing", "rolled_back", "negative_win_evidence"),
        ("threshold", "needs_more_trials", "win_inconclusive"),
        ("simulated", "needs_more_trials", "simulation"),
    ],
)
def test_wins_or_simulated_gains_alone_cannot_unlock_promotion(two_batches, mutation, expected, reason):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    header, games = holdout
    if mutation == "simulated":
        for batch in trial, holdout:
            batch[0]["simulated"] = True
            batch[0]["conditions"]["provider"] = "fake"
    for index, game in enumerate(games):
        sh = game["advice_shadow"]
        if mutation == "empty":
            game["advice_shadow"] = None
        elif mutation == "unmatched":
            game["advice_alignment"] = {}
        elif mutation == "extra_witch":
            game["cloud_calls"].update(
                decision_requests=1, requests=1, completed=1, by_stage=[{"stage": "initial", "completed": 1}]
            )
        elif mutation == "flat" or (mutation == "small" and index >= 10):
            _change(game, towards=0)
        elif mutation == "harmful":
            _change(game, towards=0, away=1)
        elif mutation == "noise":
            _change(game, opportunities=2, selected=2, calls=6, complete=2, control_changed=1)
            sh["cloud_calls"].update(requests=6, completed=6)
        elif mutation == "no_benefit":
            sh["vote_futures"].update(favored_advice=0, same_winner=3, stable_favored_advice=0)
        elif mutation == "fragile":
            sh["vote_futures"].update(favored_advice=2, same_winner=1, stable_favored_advice=0)
        elif mutation == "unverified_source":
            header["sources"].pop("held_out_fingerprint", None)
        elif mutation == "unsafe":
            game["fallback_count"] = 1
        elif mutation == "missing_receipt":
            game["cloud_calls"] = None
        elif mutation == "missing_shadow_receipt":
            sh["cloud_calls"]["unconfirmed"] = 1
        elif mutation == "shadow_truncated":
            sh["cloud_calls"]["truncated"] = 1
        elif mutation == "missing_phase":
            game.pop("prompted_decisions_by_phase")
        elif mutation == "wrong_phase":
            game["prompted_decisions_by_phase"] = {"NIGHT_WOLF_ACTION": 2}
        elif mutation == "split_noise":
            for batch in trial, holdout:
                batch[0]["conditions"]["shadow_decisions"] = 4
            game.update(tips_requested=4, tips_in_prompt=4, prompted_decisions_by_phase={"DAY_VOTE": 4})
            next(iter(game["advice_alignment"].values()))["prompted"].update(eligible=4, aligned=2, contrary=2)
            _change(
                game,
                opportunities=4,
                selected=4,
                calls=12,
                complete=4,
                changed=2,
                stable=2,
                stable_changed=2,
                control_changed=1,
                replay_changed=1,
                directional=2,
            )
            sh["cloud_calls"].update(requests=12, completed=12)
            sh["vote_futures"].update(cases=2, runs=6, same_winner=3)
        elif mutation == "regression" and game["camp"] == "village":
            game["role_scores"]["Seer"]["task"] = 68
        elif mutation == "role_missing":
            game.pop("role_scores")
        elif mutation == "losing" or mutation == "threshold" and index < 2:
            game["winner"] = "village" if game["camp"] == "wolf" else "wolf"
            game["ending"] = "all_wolves_dead" if game["winner"] == "village" else "all_gods_dead"
    report = assess(trial, holdout)
    assert report["status"] == expected
    assert report["recommended_version"] == "actor-v1"
    assert reason in report["holdout"]["reasons"]


def test_inconsistent_direction_counts_or_different_mirror_sides_are_rejected(two_batches):
    from backend.eval.advice_promotion import assess

    for change in ("direction", "role", "negative", "arm", "future", "nonfinite", "wrong_role", "false_stability"):
        trial, holdout = deepcopy(two_batches)
        game = holdout[1][0]
        sh = game["advice_shadow"]
        if change == "direction":
            _change(game, towards=2)
        elif change == "role":
            sh["by_role"]["Werewolf"]["towards"] = 0
        elif change == "negative":
            game["fallback_count"] = -1
        elif change == "arm":
            game["candidate_camp"] = "village"
        elif change == "future":
            sh["vote_futures"]["runs"] = 99
        elif change == "wrong_role":
            sh["by_role"] = {"Villager": sh["by_role"]["Werewolf"]}
        elif change == "false_stability":
            sh["vote_futures"]["stable_favored_control"] = 1
        elif change == "nonfinite":
            game["role_scores"]["Seer"]["task"] = float("nan")
        with pytest.raises(ValueError):
            assess(trial, holdout)


def test_learned_cli_and_offline_review_share_the_same_decision(tmp_path, monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from scripts.experiments import track_c_learned as learned
    from scripts.experiments.track_c_review import review
    from tests.test_track_b_model_pair import options
    from tests.test_track_c_learned import snapshot

    def no_call(*args, **kwargs):
        pytest.fail("unexpected model call")

    monkeypatch.setattr(DeepSeekClient, "complete", no_call)
    report = learned.run(options(tmp_path), *snapshot())
    check = review(tmp_path)
    assert all(report[k] == v for k, v in check.items())
    assert not report["ready_for_holdout"] and "simulation" in report["trial"]["reasons"]
    assert report["recommended_version"] == "actor-v1"
    assert len(report["trial"]["roles"]) >= 4
    for game in report["games"]:
        assert game["score_version"] == "v5-action-evidence"
        assert all(set(r) == {"task", "process", "players"} for r in game["role_scores"].values())
        assert sum(r["players"] for r in game["role_scores"].values()) == 7


def test_blocked_batches_do_not_claim_a_completed_regression(two_batches):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    for game in holdout[1]:
        game["cloud_calls"] = None
    report = assess(trial, holdout)
    assert not report["regression_completed"] and not report["adoption_verified"]
    assert "unverified_model" in report["holdout"]["reasons"]


def test_wolf_arm_cannot_supply_a_seer_check(two_batches):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    game = holdout[1][0]
    for source in game["advice_shadow"]["by_check"], game["advice_alignment"]:
        source["checked_vote"] = source.pop("kept_pledge")
    with pytest.raises(ValueError):
        assess(trial, holdout)


def test_optional_diagnostics_keep_failures_in_the_gate_and_exclude_both_arms_from_subsets(tmp_path, two_batches):
    from scripts.experiments.track_c_review import review

    trial, holdout = deepcopy(two_batches)
    arms = {(g["seed"], g["camp"]): g for g in trial[1]}
    arms[1301, "wolf"]["fallback_count"] = 1
    arms[1301, "wolf"]["model_decisions"] = 19
    arms[1302, "village"]["advice_shadow"]["arm_issues"] = {"repair": 1}
    arms[1303, "wolf"]["cloud_calls"]["errors"] = {"rate_limit": 1}
    arms[1304, "wolf"]["prompted_decisions_by_phase"] = {}
    trial[1].remove(arms[1305, "village"])
    a, b = tmp_path / "trial", tmp_path / "holdout"
    _write(a, trial)
    _write(b, holdout)
    original = review(a, b)
    report = review(a, b, diagnostics=True)
    assert report["status"] == "rolled_back" and report["trial"]["summary"]["pairs"] == 9
    raw = report["trial"].pop("diagnostics")
    assert report["holdout"].pop("diagnostics")["with_replays"]["pairs"] == 10
    assert report == original
    assert raw["excluded"] == {
        "1301": ["unsafe_game", "unverified_model"],
        "1302": ["unverified_shadow"],
        "1303": ["unverified_model"],
        "1304": ["missing_delivery", "unverified_shadow"],
        "1305": ["missing_arms"],
    }
    assert raw["model_only"] == {"pairs": 7, "games": 14, "village_wins": 7, "advised_wins": 14}
    assert raw["with_replays"] == {
        "pairs": 5,
        "games": 10,
        "village_wins": 5,
        "advised_wins": 10,
        "stable": 10,
        "stable_changed": 10,
        "towards": 10,
        "away": 0,
    }


def test_diagnostics_without_full_evidence_never_invent_controlled_replays(tmp_path):
    from scripts.experiments.track_c_review import review

    trial = _batch(1301, pairs=1)
    for game in trial[1]:
        game.pop("advice_shadow")
    _write(tmp_path / "a", trial)
    details = review(tmp_path / "a", diagnostics=True)["trial"]["diagnostics"]
    assert details["model_only"]["games"] == 2
    assert details["with_replays"] is None
    assert details["excluded"] == {"1301": ["missing_shadow"]}


def test_zero_opportunity_is_not_a_controlled_sample():
    from backend.eval.advice_promotion import assess

    trial = _batch(1301, pairs=1)
    shadow = trial[1][0]["advice_shadow"]
    shadow.update(by_role={}, by_check={}, totals=_rates(Counter()))
    shadow["cloud_calls"].update(requests=0, completed=0)
    shadow["vote_futures"] = dict.fromkeys(shadow["vote_futures"], 0)
    result = assess(trial, diagnostics=True)["trial"]["diagnostics"]
    assert result["model_only"]["games"] == 2
    assert result["with_replays"] is None
    assert result["excluded"] == {"1301": ["no_replay_opportunity"]}


def test_replay_diagnostics_locate_the_exact_arm_without_changing_eligibility():
    from backend.eval.advice_promotion import assess

    trial = _batch(1301, pairs=3)
    games = {(g["seed"], g["camp"]): g for g in trial[1]}
    games[1301, "wolf"]["advice_shadow"]["excluded"] = {"unverified": 2, "unsupported": 3}
    games[1302, "village"]["advice_shadow"]["issues_by_arm"] = {
        "hidden": {"policy_overridden": 1},
        "repeat": {"untrusted text": 1},
    }
    games[1302, "wolf"]["advice_shadow"]["cloud_calls"]["errors"] = {"rate_limit": 1}
    without = assess(trial)
    with_details = assess(trial, diagnostics=True)
    details = with_details["trial"].pop("diagnostics")
    assert with_details == without
    assert details["with_replays"]["pairs"] == 1
    assert details["shadow_gaps"] == {
        "1301": {"wolf": ["original_unverified"]},
        "1302": {"wolf": ["replay_receipt"], "village": ["hidden_policy_overridden", "repeat_issue"]},
    }


@pytest.mark.parametrize("tested,sensitive", [(1, 1), (0, 0), (None, None)])
def test_counterplay_must_leave_verified_net_benefit_in_the_holdout(two_batches, tested, sensitive):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    for game in holdout[1]:
        future = game["advice_shadow"]["vote_futures"]
        if tested is None:
            future.pop("reaction_tested")
            future.pop("reaction_sensitive")
        else:
            future.update(reaction_tested=tested, reaction_sensitive=sensitive)
    report = assess(trial, holdout)
    assert report["status"] == "needs_more_trials"
    assert report["trial"]["vote_futures"]["robust_advice_min"] == 20
    assert report["holdout"]["vote_futures"]["robust_advice_min"] == 0
    assert "counterplay_inconclusive" in report["holdout"]["reasons"]
    assert report["adoption_verified"]  # Behaviour still changed, its value is a separate question.


def test_cross_game_counts_cannot_pair_a_gain_with_some_other_games_reaction(two_batches):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    for i, game in enumerate(holdout[1]):
        future = game["advice_shadow"]["vote_futures"]
        if i % 2:
            future.update(stable_favored_advice=0, favored_advice=0, same_winner=3)
        else:
            future.update(reaction_tested=0)
    result = assess(trial, holdout)
    assert "counterplay_inconclusive" in result["reasons"]
    counts = result["holdout"]["vote_futures"]
    assert counts["stable_favored_advice"] == counts["reaction_tested"] == 10
    assert counts["robust_advice_min"] == 0


@pytest.mark.parametrize("tested,sensitive", [(1, 2), (2, 0), (0, 1), (True, 0), (1, -1)])
def test_counterplay_counts_must_fit_the_recorded_cases(two_batches, tested, sensitive):
    from backend.eval.advice_promotion import assess

    trial = deepcopy(two_batches[0])
    trial[1][0]["advice_shadow"]["vote_futures"].update(reaction_tested=tested, reaction_sensitive=sensitive)
    with pytest.raises(ValueError):
        assess(trial)


def test_counterplay_support_for_control_offsets_support_for_advice(two_batches):
    from backend.eval.advice_promotion import assess

    trial, holdout = deepcopy(two_batches)
    for i, game in enumerate(holdout[1]):
        future = game["advice_shadow"]["vote_futures"]
        if i < 8:
            future.update(favored_advice=0, favored_control=3, stable_favored_advice=0, stable_favored_control=1)
        elif i < 12:
            future.update(reaction_sensitive=1)
    result = assess(trial, holdout)
    counts = result["holdout"]["vote_futures"]
    assert counts["stable_favored_advice"] == 12
    assert counts["robust_advice_min"] == counts["robust_control_max"] == 8
    assert result["reasons"] == ["counterplay_inconclusive"]
