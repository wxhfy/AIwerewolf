import json

import pytest


def _pair():
    return {
        "question": "2号，为什么支持3号？",
        "public_evidence": ["3号投给了2号"],
        "before": "我没说过支持他。",
        "after": "是他投给了我，不能倒过来说。",
        "observation": {"secret": "私有视角"},
        "phase": "DAY_SPEECH",
        "seed": 7,
    }


def test_blind_prompts_have_no_side_labels_ids_or_private_observation():
    from scripts.experiments.reply_blind import blind_prompt

    left = json.loads(blind_prompt(_pair(), reverse=False))
    right = json.loads(blind_prompt(_pair(), reverse=True))
    assert set(left) == {"question", "public_evidence", "A", "B"}
    assert left["A"] == right["B"] == _pair()["before"]
    assert left["B"] == right["A"] == _pair()["after"]
    assert left["public_evidence"] == right["public_evidence"]
    assert "私有视角" not in str(left)


def test_blind_summary_separates_position_bias_from_a_tie_and_fails_closed():
    from scripts.experiments.reply_blind import summarize

    normal = {"answers": "A", "facts": "B", "logic": "tie"}
    reverse = {"answers": "B", "facts": "A", "logic": "tie"}
    report = summarize([(normal, reverse), (normal, normal)])
    assert report["answers"] == {"before": 1, "after": 0, "tie": 0, "unstable": 1}
    assert report["facts"] == {"before": 0, "after": 1, "tie": 0, "unstable": 1}
    assert report["logic"]["tie"] == 2
    with pytest.raises(ValueError):
        summarize([(normal, {"answers": "A"})])
    with pytest.raises(ValueError):
        summarize([(normal, dict(reverse, facts="after"))])


def test_local_judge_schema_prevents_commentary_in_place_of_votes():
    import httpx

    from scripts.experiments.reply_blind import judge

    def serve(request):
        body = json.loads(request.content)
        schema = body["response_format"]["json_schema"]["schema"]
        assert set(schema["required"]) == {"answers", "facts", "logic"}
        assert schema["additionalProperties"] is False
        for prop in schema["properties"].values():
            assert prop["enum"] == ["A", "B", "tie"]
        return httpx.Response(
            200,
            json={"model": "local", "choices": [{"message": {"content": '{"answers":"A","facts":"B","logic":"tie"}'}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(serve), base_url="http://127.0.0.1") as client:
        assert judge(client, _pair(), reverse=True, model="local")["facts"] == "B"


@pytest.mark.parametrize("bias", ["A", "tie", "wrong", None])
def test_calibration_requires_correct_order_invariant_decisions_before_real_pairs(monkeypatch, bias):
    from scripts.experiments import reply_blind as blind

    seen = []
    pair = _pair()

    def judge(client, item, *, reverse, model):
        seen.append((item is pair, reverse))
        index = (len(seen) - 1) // 2
        expected = ["before", "after", "before", "tie", "after"][index]
        choice = {"before": "B" if reverse else "A", "after": "A" if reverse else "B", "tie": "tie"}[expected]
        if bias == "wrong" and index == 1:
            choice = "B" if reverse else "A"
        if bias in ("A", "tie"):
            choice = bias
        return dict.fromkeys(blind.DIMENSIONS, choice)

    monkeypatch.setattr(blind, "judge", judge)
    result = blind.evaluate(None, [pair], model="local")
    assert result["calibration"]["passed"] == (bias is None)
    assert all(seen[i][1] != seen[i + 1][1] for i in range(0, len(seen), 2))
    if bias:
        assert len(seen) == 8 and not any(real for real, _ in seen)
        assert "counts" not in result
        assert result["calibration"]["checks"]["facts"] == ("unstable" if bias == "A" else "incorrect")
    else:
        assert result["counts"]["answers"]["after"] == 1
        assert len(seen) == 10 and seen[-1][0]
