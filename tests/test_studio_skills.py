from backend.eval.decision_benchmark import Case
from backend.eval.studio_skills import belief_changes
from backend.eval.studio_skills import effects
from backend.eval.studio_skills import summarize


def test_changes_distinguish_direction_and_magnitude():
    cases = [Case("belief", 0, "", 0.25), Case("belief", 0, "", 0.75)]
    assert belief_changes(cases, [0.25, 0.75]) == {"complete": 1, "direction": 1, "delta_mae": 0}
    assert belief_changes(cases, [0.5, 0.5])["delta_mae"] == 0.5
    assert belief_changes(cases, [None, 0.75])["delta_mae"] is None


def test_speech_shift_controls():
    observed = effects(
        "1", "2", {"1"}, [("2", "3", "2"), ("1", "3", "2"), ("4", "3", "2"), ("5", "2", "3")], {"4": "2", "5": "2"}
    )
    assert observed["persuade"] == [0, 2]
    assert observed["mislead"] == [0, 2]
    assert observed["follow"] == [2, 2]
    assert observed["coordinate"] == [0, 0]
    assert effects("1", "2", {"2"}, [("4", "3", "2")], {"4": "2"})["coordinate"] == [1, 1]


def test_holdout_never_uses_own_outcome():
    games = []
    for seed in range(10):
        for wolf, village in (("a", "b"), ("b", "a")):
            games.append(
                {
                    "seed": seed,
                    "teams": {"wolf": wolf, "village": village},
                    "winner": "wolf" if wolf == "a" else "village",
                    "skills": {"a": {"plan": [1, 1]}, "b": {"plan": [0, 1]}},
                }
            )
    report = summarize(games, ["a", "b"])
    assert report["validation"]["plan"] == {"pick": "a", "wins": 5, "losses": 0, "ties": 0}
    for game in games[10:]:
        game["skills"]["a"]["plan"] = [-1, 1]
        game["winner"] = "wolf"
    assert summarize(games, ["a", "b"])["validation"]["plan"] == {"pick": "a", "wins": 0, "losses": 0, "ties": 5}
    assert not summarize(games[:-2], ["a", "b"])["validation"]


def test_conflicts_are_reconstructed_and_cannot_mix():
    import pytest

    from scripts.experiments.benchmark_studio import report
    from scripts.experiments.decision_benchmark import run

    new = run(441, 4, None, "a", "fixture", conflict=True)
    plain = run(441, 4, None, "b", "fixture")
    data = report([new])
    assert data["records"][0]["changes"]["complete"] == 4
    assert data["records"][0]["changes"]["direction"] == 0
    assert sum("证词" in c["prompt"] for c in data["cases"]) == 8
    with pytest.raises(ValueError):
        report([new, plain])
    new["conditions"]["version"] = 1
    with pytest.raises(ValueError):
        report([new])


def test_only_prior_paired_probes_can_predict(tmp_path):
    import json

    from backend.eval.decision_benchmark import build_suite
    from scripts.experiments.decision_benchmark import run
    from scripts.experiments.studio_arena import prior_probe

    records = [run(441, 4, None, name, "fixture", conflict=True) for name in ("a", "b")]
    for record in records:
        record.update(provider="siliconflow", simulated=False)
    for row, case in zip(records[0]["rows"], build_suite(441, 4, conflict=True), strict=True):
        row["value"] = case.answer
    (tmp_path / "20261224010101000001abcdef12.json").write_text(json.dumps({"records": records}))
    assert not prior_probe(tmp_path, ["a", "b"], "20261224010000000000")
    assert not prior_probe(tmp_path, ["a", "c"], "20261224020000000000")
    assert prior_probe(tmp_path, ["b", "a"], "20261224020000000000")["picks"] == {
        "belief": "a",
        "update": "a",
        "vote": "a",
    }


def test_private_events_excluded_and_vote_sign(monkeypatch):
    from types import SimpleNamespace as NS

    from backend.eval import studio_skills

    def speech(visibility, text):
        return NS(
            day=1,
            visibility=visibility,
            type=NS(value="CHAT_MESSAGE"),
            phase=NS(value="DAY_SPEECH"),
            payload={"actor_id": "1", "speech": text, "reasoning": "hidden"},
        )

    point = NS(
        alive_players=[NS(id=str(i)) for i in range(1, 5)],
        events=[speech("private", "我投4号"), speech("public", "我投2号")],
        votes={"3": "2", "4": "3"},
    )
    captured = []

    def listener(seats, day, voter, history, seed):
        captured.append((voter, history, seed))
        return "2" if history else "1"

    monkeypatch.setattr(studio_skills, "_listen", listener)
    result = studio_skills.diagnose(
        {(1, False): point},
        {"1"},
        {"1": "w", "2": "v", "3": "v", "4": "v"},
        [{"voter": 1, "village_to_wolf": 2, "wolf_to_village": 0, "runs": 3}],
        1,
    )
    assert result["w"]["mislead"] == [2, 2]
    assert result["w"]["plan"] == [-2, 3]
    assert "hidden" not in str(captured) and "我投4号" not in str(captured)
    assert len(captured) == 4 and captured[0][2] == captured[2][2]


def test_conflict_oracle_recomputed_from_text():
    import re
    from itertools import product

    from backend.eval.decision_benchmark import build_suite

    for c in build_suite(70, 10, conflict=True):
        if c.kind != "belief":
            continue
        _, _, n, a, b, b2, d, d2, f, h, k, h2, target, _, _ = map(int, re.findall(r"\d+", c.prompt))
        assert (b, d, h) == (b2, d2, h2)
        answers = []
        for bits in product([0, 1], repeat=7):
            seat = (0, *bits)
            if sum(bits) != 3 or seat[h] != int("号是狼人" in c.prompt):
                continue
            if [seat[a] != seat[b], seat[b] == seat[d], seat[d] + seat[f] + seat[h] == k].count(True) == n:
                answers.append(seat[target])
        assert c.answer == sum(answers) / len(answers)


def test_first_probe_stays_frozen_across_swaps():
    from scripts.experiments.studio_arena import Scenario
    from scripts.experiments.studio_arena import Tournament
    from scripts.experiments.studio_arena import model_series
    from scripts.experiments.studio_arena import schedule

    def batch(seed):
        scenario = Scenario(name="one", players=7, seeds=[seed], weights=[0, 0, 0, 100])
        task = Tournament(names=["a", "b"], scenario=scenario, cloud=True)
        games = [
            {
                **job,
                "lineup": [1],
                "issues": [],
                "skills": {"a": {}, "b": {}},
                "rounds": [],
                "winner": next(k for k, v in job["teams"].items() if v == "b"),
                "receipts": {n: {"completed": 1, "missing_receipts": 0} for n in task.names},
            }
            for job in schedule(task)
        ]
        return {
            "task": task.model_dump(),
            "total": 2,
            "games": games,
            "execution": "cloud",
            "protocol": "mirror-v1",
            "version": 2,
            "probe": {"run": str(seed), "pairs": 2, "picks": {"vote": "a" if seed == 0 else "b"}},
        }

    batches = [batch(i) for i in range(10)]
    report = model_series(batches)[0]
    assert report["skills"]["probe"]["results"]["vote"] == {"pick": "a", "wins": 0, "losses": 10, "ties": 0}
    assert "probe" not in model_series(batches[:-1])[0]["skills"]
    batches[0]["probe"] = None
    assert "probe" not in model_series(batches)[0]["skills"]
