import json
from itertools import product

import pytest

from backend.eval.decision_benchmark import build_suite
from backend.eval.decision_benchmark import evaluate
from backend.eval.decision_benchmark import posterior
from backend.eval.decision_benchmark import vote_values
from scripts.experiments.decision_benchmark import compare
from scripts.experiments.decision_benchmark import render
from scripts.experiments.decision_benchmark import run


def test_exact_vote_values_against_uniform_expansion():
    moves = [(1, 2, 1), (2, 3, 3), (3, 2, 2), (1, 3, 1)]
    prices = [10, 80, 40]
    expected = [0, 0, 0]
    for votes in product(*[[a] * n + [b] * (4 - n) for a, b, n in moves]):
        for i in range(3):
            counts = [2 * votes.count(v) + int(votes[0] == v) + 2 * (i + 1 == v) for v in (1, 2, 3)]
            expected[i] += (30 if counts.count(max(counts)) > 1 else prices[counts.index(max(counts))]) / 256
    assert list(vote_values(moves, 4, prices, 30)) == expected


def test_uniform_posterior():
    assert posterior([((1, 3, 5), 1), ((2, 3, 6), 2), ((1, 4, 6), 1)], 2) == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        posterior([((1,), 1), ((1,), 0)], 1)


def test_stable_hidden_key_and_controls():
    suite = build_suite(42, 4)
    assert suite == build_suite(42, 4) and suite != build_suite(43, 4)
    assert len(suite) == 16 and len({c.prompt for c in suite}) == 16
    answers = [c.answer for c in suite]
    score = evaluate(suite, answers)
    assert score["correct"] == 16 and score["pairs"] == 8 and score["loss_pp"] == 0
    assert score["switch_pairs"] == 2 and score["hold_pairs"] == 2
    assert score["probability_mse"] == 0
    partial = evaluate(suite, [None] * 16)
    assert partial["answered"] == partial["correct"] == partial["pairs"] == 0
    assert partial["loss_pp"] is None and partial["probability_mse"] is None
    with pytest.raises(ValueError):
        evaluate(suite, answers[:-1])


class Client:
    def __init__(self):
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)
        if len(self.calls) == 1:
            raise TimeoutError
        content = ["secret-draft", "true", "2", "0.5"][len(self.calls) % 4]
        return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}


def test_isolated_calls_and_no_raw_outputs():
    client = Client()
    result = run(7, 2, client, "<script>", "test")
    assert len(client.calls) == 8 and all(len(m) == 2 for m in client.calls)
    assert "secret-draft" not in json.dumps(result)
    assert result["rows"][0]["status"] == "timeout"
    assert result["rows"][3]["status"] == "invalid"
    assert result["rows"][4]["status"] == "invalid"
    html = render(compare([result]))
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_reject_incompatible_comparison_and_rescore():
    a = run(4, 2, None, "first", "fixture")
    b = run(4, 2, None, "second", "fixture")
    a["score"]["correct"] = 99
    assert compare([a, b])[0]["score"]["correct"] <= 8
    with pytest.raises(ValueError):
        compare([a, run(5, 2, None, "other", "fixture")])
    with pytest.raises(ValueError):
        compare([a, a])
    with pytest.raises(ValueError):
        compare([a, run(4, 2, Client(), "third", "test")])


def test_shared_questions_and_fixed_policy_are_distinct():
    from scripts.experiments.decision_benchmark import shared_scores

    suite = build_suite(441, 2)
    a = run(441, 2, None, "a", "fixture")
    b = run(441, 2, None, "b", "fixture")
    for i, c in enumerate(suite):
        a["rows"][i]["value"] = 3 if c.kind == "vote" else 0.5
        if i not in [4, 5]:
            b["rows"][i].update(status="invalid", value=None)
    samples = compare([a, b])
    scores = shared_scores(samples, suite)
    assert scores[0]["votes"] == scores[1]["votes"] == 2
    assert scores[0]["beliefs"] == 0 and scores[0]["probability_mse"] is None
    assert scores[0]["loss_pp"] == 0
    assert samples[0]["score"]["loss_pp"] > 0
    assert "固定投 3 号" in render(samples)


def test_truncation_does_not_count_as_success():
    from scripts.experiments.decision_benchmark import ask

    class Truncated:
        def complete(self, *args, **kwargs):
            return {"choices": [{"finish_reason": "length", "message": {"content": "1"}}]}

    assert ask(Truncated(), build_suite(10, 2)[0]) == ("truncated", None)


def test_cli_offline_roundtrip(tmp_path, monkeypatch):
    import sys

    from scripts.experiments.decision_benchmark import main

    path = tmp_path / "answers.json"
    page = tmp_path / "report.html"
    monkeypatch.setattr(sys, "argv", ["benchmark", "run", "--output", str(path)])
    main()
    assert json.loads(path.read_text())["simulated"]
    with pytest.raises(SystemExit):
        main()
    monkeypatch.setattr(sys, "argv", ["benchmark", "report", str(path), "--output", str(page)])
    main()
    assert "未调用模型" in page.read_text() and page.read_text().count("<details>") == 8


@pytest.mark.parametrize("change", ["index", "budget", "digest", "missing", "bool", "status"])
def test_report_rejects_inconsistent_receipts(change):
    record = run(441, 2, None, "example", "fixture")
    row = record["rows"][0]
    if change == "index":
        row["index"] = 1
    if change == "budget":
        record["conditions"]["params"]["max_tokens"] = 400
    if change == "digest":
        record["conditions"]["digest"] = "wrong"
    if change == "missing":
        record["rows"].pop()
    if change == "bool":
        row["value"] = True
    if change == "status":
        row["status"] = "timeout"
    with pytest.raises(ValueError):
        compare([record])


def test_no_identity_answer_suppresses_identity_scores():
    a = run(441, 2, None, "a", "fixture")
    for row in a["rows"]:
        row.update(status="invalid", value=None)
    report = render(compare([a]))
    assert "无有效回答" in report and "无共同有效题" in report
