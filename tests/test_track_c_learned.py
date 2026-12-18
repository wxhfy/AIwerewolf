"""Same planner and roster, only a frozen, phase-specific advice snapshot changes."""

import json

import pytest

from backend.domains.werewolf.lessons import advice_for
from tests.test_track_b_model_pair import options


def snapshot():
    return {
        role: {"DAY_VOTE": [advice_for("DAY_VOTE", role, "vote")]} for role in ("Werewolf", "Villager", "Seer", "Witch")
    }, {"source_games": 3, "source_models": ["test"], "source_fingerprint": "frozen"}


def test_advice_is_seen_only_by_candidate_on_eligible_turns(tmp_path, monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient
    from scripts.experiments import track_c_learned as experiment

    sent = []

    def complete(client, messages, **kwargs):
        for msg in messages:
            if msg["content"].startswith("AIWEREWOLF_HARNESS_DECISION\n"):
                ctx = json.loads(msg["content"].partition("\n")[2])["decision_context"]
                for entry in ctx["external_knowledge"]:
                    assert ctx["situation"]["phase"] == "DAY_VOTE"
                    assert entry["content"] == snapshot()[0][ctx["identity"]["role"]]["DAY_VOTE"]
                    sent.append(entry["content"])
        return FakeLLMClient().complete(messages, **kwargs)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    opts = options(tmp_path, local_port=8123, model="test", model_revision="artifact")
    result = experiment.run(opts, *snapshot())
    a, b = result["games"]
    assert a["lineup"] == b["lineup"] and a["candidate_camp"] != b["candidate_camp"]
    assert result["totals"]["tips_in_prompt"] == len(sent) > 0
    assert all(g["model_decisions"] == g["decisions"] and g["baseline_tips"] == 0 for g in (a, b))
    assert result["status"] == "needs_more_trials" and result["retained_version"] == "actor-v1"
    assert result["summary"]["pairs"] == 1
    assert all(
        s not in json.dumps(result, ensure_ascii=False) for s in ("核对目标", "raw_output", "reasoning", "persona")
    )
    sent.clear()
    assert experiment.run(opts, *snapshot()) == result and not sent


def test_simulation_cannot_promote_and_resume_rejects_changes(tmp_path):
    from scripts.experiments import track_c_learned as experiment

    opts = options(tmp_path)
    tips, stats = snapshot()
    report = experiment.run(opts, tips, stats)
    assert report["simulated"] and report["status"] == "needs_more_trials"
    assert report["totals"]["tips_in_prompt"] == 0 < report["totals"]["tips_requested"]
    with pytest.raises(ValueError, match="different"):
        experiment.run(opts, tips, dict(stats, source_fingerprint="new"))
    with pytest.raises(ValueError, match="different"):
        experiment.run(opts, {"Villager": tips["Villager"]}, stats)
    path = tmp_path / "901-wolf.json"
    path.write_text(path.read_text().replace('"seed": 901', '"seed": 999'))
    with pytest.raises(ValueError, match="checksum"):
        experiment.run(opts, tips, stats)


def test_learning_gate_rejects_unverified_or_empty_advice(tmp_path):
    from scripts.experiments import track_c_learned as experiment

    tips, stats = snapshot()
    for invalid, meta in [
        ({}, stats),
        (tips, dict(stats, source_games=1)),
        ({"Villager": {"DAY_VOTE": ["不合规"]}}, stats),
    ]:
        with pytest.raises(ValueError):
            experiment.run(options(tmp_path), invalid, meta)
    assert not list(tmp_path.iterdir())


def test_even_winning_pairs_cannot_hide_degradation(tmp_path, monkeypatch):
    from scripts.experiments import track_c_learned as experiment

    original = experiment._game

    def fallback(*args):
        result = original(*args)
        result.update(fallback_count=1, winner=result["candidate_camp"])
        return result

    monkeypatch.setattr(experiment, "_game", fallback)
    report = experiment.run(options(tmp_path), *snapshot())
    assert report["summary"]["win_rate"] == 1.0
    assert report["status"] == "rolled_back" and report["retained_version"] == "actor-v1"


def test_cloud_trial_summarizes_both_camps_without_storing_responses(tmp_path, monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient
    from scripts.experiments import track_c_learned as experiment

    name = "Qwen/Qwen2.5-7B-Instruct"
    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-trial-key")

    def complete(client, messages, **kwargs):
        return {**FakeLLMClient().complete(messages, **kwargs), "model": name, "usage": {"total_tokens": 7}}

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    report = experiment.run(options(tmp_path, siliconflow=True, model=name, model_revision="test"), *snapshot())
    calls = report["cloud_calls"]
    assert calls["completed"] >= report["totals"]["model_decisions"] > 0
    assert calls["tokens"] == calls["completed"] * 7
    assert calls["completed"] == sum(g["cloud_calls"]["completed"] for g in report["games"])
    assert all("fixture-trial-key" not in p.read_text() for p in tmp_path.iterdir())
