import pytest

from backend.eval.decision_benchmark import build_suite
from scripts.experiments.benchmark_baselines import study


def test_pair_blind_bounds_and_reproducibility():
    report = study([441], 2)
    assert report == study([441], 2)
    assert report["vote_items"] == 4
    assert report["policies"]["fixed_3"]["accuracy"] == 0.75
    upper = report["policies"]["constant_within_pair"]
    assert upper["accuracy"] == 0.75 and upper["switch"] == 0 and upper["hold"] == 1
    assert upper["loss_pp"] > 0
    assert report["policies"]["exact"]["loss_pp"] == 0
    assert report["policies"]["uniform"]["switch"] == pytest.approx(1 / 9)
    assert report["min_pair_mse"] > 0
    assert report["prior_mse"] >= report["min_pair_mse"]


def test_seeds_are_distinct():
    with pytest.raises(ValueError):
        study([1, 1], 2)
    with pytest.raises(ValueError):
        study([], 2)


def test_single_factor_changes():
    import re
    from collections import defaultdict

    cases = defaultdict(list)
    for c in build_suite(101, 10):
        cases[c.kind, c.pair].append(c)
    for (kind, i), (a, b) in cases.items():
        pattern = r"[4-7]号警长" if kind == "vote" else r"恰有[12]狼"
        assert a.prompt != b.prompt and re.sub(pattern, "", a.prompt, count=1) == re.sub(pattern, "", b.prompt, count=1)
        if kind == "vote":
            assert (a.answer != b.answer) == (i % 2 == 0)
        else:
            assert abs(a.answer - b.answer) >= 0.25


def test_rotation_is_equivariant_and_balances_every_position():
    from scripts.experiments.benchmark_baselines import rotation_check
    from scripts.experiments.decision_benchmark import compare
    from scripts.experiments.decision_benchmark import run

    suites = [build_suite(441, 2, rotation=r) for r in range(3)]
    for group in zip(*suites, strict=True):
        a, b, c = group
        if a.kind == "belief":
            assert a == b == c
        else:
            assert {a.answer, b.answer, c.answer} == {1, 2, 3}
            assert b.values == (a.values[2], a.values[0], a.values[1])
            assert c.values == (a.values[1], a.values[2], a.values[0])
            assert len({item.prompt for item in group}) == 3
    records = [run(441, 2, None, "fixed", "fixture", rotation=i) for i in range(3)]
    with pytest.raises(ValueError):
        compare(records[:2])
    with pytest.raises(ValueError):
        rotation_check([records[0]] * 3)
    result = rotation_check(records)
    assert result["accuracy"] == pytest.approx(1 / 3)
    assert result["consistent"] == 0
    assert result["complete"] == 4
    records[2]["model"] = "other"
    with pytest.raises(ValueError):
        rotation_check(records)
