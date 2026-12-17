import json

import pytest


def test_blind_packets_are_shuffled_anonymous_and_reject_mismatches():
    from scripts.experiments.reply_calibration import calibrate
    from scripts.experiments.reply_calibration import packet

    samples = [
        {
            "question": f"为什么选{i}号？",
            "public_evidence": ["第1天没有票"],
            "reply": f"我会先听{i}号",
            "private": "不可见",
            "predicted": i != 1,
        }
        for i in range(5)
    ]
    first = packet(samples, seed=1)
    second = packet(samples, seed=2)
    assert first != second and {r["id"] for r in first} == {r["id"] for r in second}
    assert "不可见" not in str(first) and "predicted" not in str(second)
    assert all(row["answers"] is None and row["facts"] is None for row in first)

    def fill(rows):
        return [{**r, "answers": "1号" not in r["question"], "facts": True} for r in rows]

    a, b = fill(first), fill(second)
    report = calibrate(samples, a, b)
    assert report["answers"]["kappa"] == 1 and report["answers"]["agreed"] == 5
    assert report["answers"]["confusion"] == {"tp": 4, "tn": 1, "fp": 0, "fn": 0}
    assert report["facts"]["kappa"] is None
    assert "为什么" not in json.dumps(report, ensure_ascii=False)
    b[0]["answers"] = not b[0]["answers"]
    assert calibrate(samples, a, b)["answers"]["agreed"] == 4
    for invalid in (second, b[1:], b + [b[1]], [{**b[0], "reply": "tampered"}, *b[1:]]):
        with pytest.raises(ValueError):
            calibrate(samples, a, invalid)
