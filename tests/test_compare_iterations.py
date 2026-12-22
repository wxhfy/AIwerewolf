"""Cross-version diagnostics must not turn missing evidence into an apparent improvement."""

from copy import deepcopy

import pytest

from scripts.experiments.compare_iterations import ballot_breakdown
from scripts.experiments.compare_iterations import compare


def _batch(start=101, size=2, *, rev="v1"):
    cond = {
        "seed": start,
        "pairs": size,
        "provider": "siliconflow",
        "players": 9,
        "revision": "same-alias",
        "context_tokens": 12000,
        "model": "demo",
        "fingerprint": rev,
    }
    header = {
        "conditions": cond,
        "simulated": False,
        "baseline": "base",
        "candidate": "same",
        "sources": {"source_fingerprint": "fixed"},
    }
    return header, [
        {
            "seed": s,
            "lineup": str(s),
            "camp": c,
            "candidate_camp": c,
            "winner": "wolf",
            "decisions": 12,
            "model_decisions": 12,
            "invalid_action_count": 0,
            "fallback_count": 0,
            "info_leak_count": 0,
            "baseline_tips": 0,
            "tips_in_prompt": 2,
            "village_votes": {"rounds": [], "unverified_days": []},
        }
        for s in range(start, start + size)
        for c in ("village", "wolf")
    ]


def test_matching_arms_only_with_explicit_missing_measures():
    a, b = _batch(), _batch(102, 3, rev="v2")
    b[1][0].update(winner="village")
    for game in b[1]:
        game["village_exchange"] = {"live_red_days": 1, "red_report_days": 0}
    b[1].reverse()
    original = deepcopy((a, b))
    result = compare([a, b])
    assert original == (a, b)
    assert result["common_seeds"] == [102]
    before, after = result["iterations"]
    assert before["outside_comparison"] == [101]
    assert after["outside_comparison"] == [103, 104]
    assert before["games"] == after["games"] == 2
    assert before["red_report_days"] is None and after["red_report_days"] == 0
    assert after["live_red_days"] == 2
    assert after["wolf_to_village"] == 1 and after["village_to_wolf"] == 0
    assert after["stable_changed"] is None and after["unanimous_reversal"] is None
    assert "promoted" not in str(result)


@pytest.mark.parametrize("problem", ["missing", "unsafe", "non_model", "lineup", "tip_leak"])
def test_a_bad_arm_excludes_the_whole_deal_from_every_iteration(problem):
    a, b = _batch(), _batch(rev="v2")
    if problem == "missing":
        a[1].pop(0)
    else:
        a[1][0].update(
            {
                "unsafe": {"info_leak_count": 1},
                "non_model": {"model_decisions": 11},
                "lineup": {"lineup": "other"},
                "tip_leak": {"baseline_tips": 1},
            }[problem]
        )
    result = compare([a, b])
    assert result["common_seeds"] == [102]
    assert 101 in result["excluded"]
    assert all(r["games"] == 2 for r in result["iterations"])


@pytest.mark.parametrize(
    "field",
    ["model", "revision", "context_tokens", "provider", "players", "source_fingerprint", "candidate", "simulated"],
)
def test_distinct_experiments_cannot_be_compared(field):
    a, b = _batch(), _batch(rev="v2")
    head = b[0]
    dest = head if field in head else head["sources"] if field in head["sources"] else head["conditions"]
    dest[field] = "different"
    with pytest.raises(ValueError):
        compare([a, b])


def test_no_comparable_deal():
    with pytest.raises(ValueError):
        compare([_batch(), _batch(500, rev="v2")])


def test_exclusive_ballot_buckets_and_one_vote_subset():
    rows = [
        {
            "day": day,
            "wolf_candidate": candidate,
            "wolf_exiled": out,
            "ballots": voters,
            "hits": len(targets),
            "wolf_targets": targets,
            "flips": flips,
        }
        for day, candidate, out, voters, targets, flips in [
            (1, True, True, 4, [1, 2], []),
            (2, False, False, 4, [], []),
            (3, True, False, 0, [], []),
            (4, True, False, 3, [], [{"from": 5, "to": 2}]),
            (5, True, False, 4, [1], []),
            (6, True, False, 5, [1, 2], [{"from": 1, "to": 2}, {"from": 3, "to": 2}]),
        ]
    ]
    assert ballot_breakdown([{"village_votes": {"rounds": rows, "unverified_days": [7]}}]) == {
        "rounds": 6,
        "wolf_exiled": 1,
        "no_wolf_candidate": 1,
        "no_good_ballot": 1,
        "no_hit": 1,
        "one_wolf_target": 1,
        "multiple_wolf_targets": 1,
        "one_vote_flip": 2,
        "consolidation_flip": 1,
        "unverified_days": 1,
    }


def test_vote_reactions_are_per_ballot_and_seed_deltas_use_both_arms():
    a, b = _batch(size=3), _batch(size=3, rev="four")
    a[1][0]["winner"] = "village"
    for i in (1, 2, 3):
        b[1][i]["winner"] = "village"
    for game in b[1]:
        game["ballot_futures"] = {
            "cases": [
                {"reaction_study": {"tested": True, "sensitive": True, "robust_reversal": False}},
                {"reaction_study": {"tested": False, "sensitive": False, "robust_reversal": False}},
            ]
        }
    before, after = compare([a, b])["iterations"]
    assert before["reactions"] is None
    assert after["reactions"] == {"tested": 6, "sensitive": 6, "robust_reversal": 0}
    assert after["village_win_delta"] == {"positive_seeds": 1, "negative_seeds": 0, "ties": 2, "paired_sign_p": 1.0}
    assert (after["wolf_to_village"], after["village_to_wolf"]) == (3, 1)
    del b[1][-1]["ballot_futures"]["cases"][0]["reaction_study"]
    assert compare([a, b])["iterations"][1]["reactions"] is None


def test_comparison_rejects_conflicting_reaction_claims_or_different_rate_budgets():
    a, b = _batch(), _batch(rev="four")
    b[0]["conditions"]["cloud_tpm"] = 40000
    with pytest.raises(ValueError, match="matching"):
        compare([a, b])
    a[0]["conditions"]["cloud_tpm"] = 40000
    for game in b[1]:
        game["ballot_futures"] = {
            "cases": [{"reaction_study": {"tested": False, "sensitive": False, "robust_reversal": True}}]
        }
    with pytest.raises(ValueError, match="reaction"):
        compare([a, b])
