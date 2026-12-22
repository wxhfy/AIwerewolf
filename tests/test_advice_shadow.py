"""Only the advice changes. No shadow decision is committed to the game."""

from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy

import pytest

from backend.llm.deepseek import DeepSeekClient
from backend.llm.fake import FakeLLMClient
from scripts.experiments import track_c_learned as experiment
from tests.test_track_b_model_pair import options
from tests.test_track_c_learned import snapshot


def _route(tmp_path, **kwargs):
    return options(tmp_path, local_port=8123, model="test", model_revision="test", **kwargs)


def _fake(client, messages, **kwargs):
    return {**FakeLLMClient().complete(messages, **kwargs), "model": client.model}


def test_shadow_disabled_by_default_and_requires_a_model(tmp_path, monkeypatch):
    monkeypatch.setattr(DeepSeekClient, "complete", _fake)
    report = experiment.run(_route(tmp_path), *snapshot())
    assert report["conditions"]["shadow_decisions"] == 0
    assert report["advice_shadow"] is None
    with pytest.raises(ValueError, match="different"):
        experiment.run(_route(tmp_path, shadow_decisions=1), *snapshot())
    for n in [-1, 101, 1]:
        with pytest.raises(ValueError, match="shadow"):
            experiment.run(options(tmp_path / "simulation", shadow_decisions=n), *snapshot())
    assert not (tmp_path / "simulation").exists()


@pytest.mark.parametrize(
    "model", ("Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-R1-0528-Qwen3-8B", "THUDM/GLM-4-9B-0414")
)
def test_replay_is_isolated_reproducible_and_separate_from_original_cloud_receipts(tmp_path, monkeypatch, model):
    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-shadow-test")
    calls = []

    def complete(client, messages, **params):
        calls.append(deepcopy((messages, params)))
        return _fake(client, messages, **params)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    opts = options(tmp_path / "base", siliconflow=True, model=model, model_revision="test")
    original = experiment.run(opts, *snapshot())
    calls.clear()
    opts.output, opts.shadow_decisions = tmp_path / "shadow", 3
    report = experiment.run(opts, *snapshot())
    shadow = report["advice_shadow"]
    assert report["totals"] == original["totals"]
    assert report["cloud_calls"] == original["cloud_calls"]
    assert report["advice_alignment"] == original["advice_alignment"]
    assert shadow["totals"]["selected"] == shadow["totals"]["stable"] > 0
    assert shadow["totals"]["changed"] == shadow["totals"]["control_changed"] == 0
    assert shadow["totals"]["directional"] > 0
    assert shadow["totals"]["towards"] == shadow["totals"]["away"] == 0
    assert shadow["cloud_calls"]["requests"] == shadow["cloud_calls"]["completed"] == 3 * shadow["totals"]["selected"]
    assert len(calls) == original["cloud_calls"]["requests"] + shadow["cloud_calls"]["requests"]
    assert shadow["by_check"]["checked_vote"]["stable"] == 1
    assert "Villager" in shadow["by_role"] and "Seer" in shadow["by_role"]
    assert not report["adoption_verified"] and report["retained_version"] == "actor-v1"
    # Per game: a replay's exact input was observed in the official game. The
    # two controls must have the same byte-level input except external knowledge.
    for game in report["games"]:
        official = calls[: game["cloud_calls"]["requests"]]
        del calls[: len(official)]
        selected = game["advice_shadow"]["totals"]["selected"]
        assert selected <= 3
        for _ in range(selected):
            arms = calls[:3]
            del calls[:3]
            duplicate, shown = sorted(arms, key=arms.count)[-1], sorted(arms, key=arms.count)[0]
            assert arms.count(duplicate) == 2 and shown in official
            source, original_params = deepcopy(shown)
            data = json.loads(source[1]["content"].partition("\n")[2])
            assert data["decision_context"]["external_knowledge"]
            data["decision_context"]["external_knowledge"] = []
            source[1]["content"] = "AIWEREWOLF_HARNESS_DECISION\n" + json.dumps(
                data, ensure_ascii=False, separators=(",", ":")
            )
            assert (source, original_params) == duplicate
    assert not calls
    assert experiment.run(opts, *snapshot()) == report and not calls
    stored = json.dumps(report, ensure_ascii=False) + "".join(p.read_text() for p in opts.output.iterdir())
    assert not any(
        s in stored
        for s in (
            "fixture-shadow-test",
            "AIWEREWOLF_HARNESS",
            "raw_output",
            "private_events",
            "target_id",
            "reasoning",
            "核对目标",
            "seer_result",
        )
    )


@pytest.mark.parametrize(
    "original,shown,hidden,repeat,expected",
    [
        ("A", "A", "B", "B", {"towards": 1, "stable_changed": 1}),
        ("B", "B", "A", "A", {"away": 1, "stable_changed": 1}),
        ("A", "A", "B", "C", {"control_changed": 1, "stable": 0, "towards": 0}),
        ("B", "A", "B", "B", {"replay_changed": 1, "stable": 0, "towards": 0}),
        ("A", "A", "A", "A", {"stable": 1, "stable_changed": 0, "towards": 0}),
        ("B", "B", "C", "C", {"stable": 1, "stable_changed": 1, "towards": 0, "away": 0}),
    ],
)
def test_directional_change_requires_two_stable_controls_and_reproduced_action(
    original, shown, hidden, repeat, expected
):
    from backend.eval.advice_shadow import compare_actions

    counts = compare_actions(original, shown, hidden, repeat, aligned={"A"})
    assert counts["complete"] == 1
    assert all(counts[key] == value for key, value in expected.items())
    generic = compare_actions(original, shown, hidden, repeat, aligned=None)
    assert generic["stable_changed"] == counts["stable_changed"]
    assert generic["directional"] == generic["towards"] == generic["away"] == 0


def test_one_failed_arm_blocks_all_adoption_and_never_retries_a_repair(tmp_path, monkeypatch):
    from backend.eval.advice_shadow import _ReplayPlanner

    calls = Counter()

    def complete(client, messages, **params):
        calls["requests"] += 1
        if calls["in_shadow"]:
            calls["shadow"] += 1
            return {"choices": [{"message": {"content": "not a decision"}}]}
        return _fake(client, messages, **params)

    original = _ReplayPlanner.next_step

    def fail_replay(*args, **kwargs):
        calls["in_shadow"] += 1
        try:
            return original(*args, **kwargs)
        finally:
            calls["in_shadow"] -= 1

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    monkeypatch.setattr(_ReplayPlanner, "next_step", fail_replay)
    report = experiment.run(_route(tmp_path, shadow_decisions=2), *snapshot())
    shadow = report["advice_shadow"]
    assert shadow["totals"]["selected"] > 0
    assert shadow["totals"]["complete"] == shadow["totals"]["towards"] == 0
    assert shadow["totals"]["stable_change_rate"] is None
    assert shadow["arm_issues"]["repair"] == calls["shadow"] == 3 * shadow["totals"]["selected"]
    assert not report["adoption_verified"] and report["totals"]["fallback_count"] == 0


@pytest.mark.parametrize(
    "case", ("towards", "unstable", "truncated", "missing_receipt", "one_bad_arm", "missing_frame", "missing_point")
)
def test_stable_model_choice_is_the_only_shadow_vote_eligible_for_local_continuations(tmp_path, monkeypatch, case):
    from backend.eval.advice_shadow import _Recorder
    from backend.eval.advice_shadow import _ReplayPlanner
    from scripts.experiments.ballot_futures import BallotStudy

    class ReplayState:
        active = False
        controls = 0

    played = []
    play = BallotStudy.play

    def record_game(game):
        state = play(game)
        played.append((state, deepcopy((state.events, state.decision_records))))
        return state

    monkeypatch.setattr(BallotStudy, "play", record_game)
    choose = _ReplayPlanner.choose

    def replay(planner):
        ReplayState.active = True
        try:
            return choose(planner)
        finally:
            ReplayState.active = False

    monkeypatch.setattr(_ReplayPlanner, "choose", replay)
    if case == "missing_point":

        def unavailable(game, *args):
            raise KeyError("Never copy provider or local detail")

        monkeypatch.setattr(BallotStudy, "compare", unavailable)
        monkeypatch.setattr(BallotStudy, "futures", lambda self: {"cases": []})

    if case == "missing_frame":
        capture = _Recorder._chat

        def miss(recorder, *args, **kwargs):
            result = capture(recorder, *args, **kwargs)
            recorder.frames.clear()
            return result

        monkeypatch.setattr(_Recorder, "_chat", miss)

    def complete(client, messages, **params):
        result = _fake(client, messages, **params)
        if not ReplayState.active:
            return result
        payload = json.loads(messages[1]["content"].partition("\n")[2])
        ctx = payload["decision_context"]
        if ctx["external_knowledge"]:
            return result
        ReplayState.controls += 1
        if ReplayState.controls == 1:
            if case == "missing_receipt":
                result.pop("model")
            if case == "truncated":
                result["choices"][0]["finish_reason"] = "length"
            if case == "one_bad_arm":
                raise TimeoutError("Never copy provider message into the report")
        if ReplayState.controls == 2 and case == "unstable":
            return result
        # The unprompted seer chooses a legal alternative to the checked wolf.
        option = payload["action_options"][1]["option_id"]
        result["choices"][0]["message"]["content"] = json.dumps(
            {"option_id": option, "response": {}, "reasoning": "fixture-only"}
        )
        return result

    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-shadow-test")
    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    tips, sources = snapshot()
    report = experiment.run(
        options(
            tmp_path, siliconflow=True, model="Qwen/Qwen2.5-7B-Instruct", model_revision="test", shadow_decisions=1
        ),
        {"Seer": tips["Seer"]},
        sources,
    )
    assert len(played) == 2
    for state, before in played:
        assert (state.events, state.decision_records) == before
    shadow = report["advice_shadow"]
    counts = shadow["totals"]
    assert counts["selected"] == int(case != "missing_frame")
    assert counts["complete"] == int(case in ("towards", "unstable", "missing_point"))
    assert counts["stable_changed"] == counts["towards"] == int(case in ("towards", "missing_point"))
    assert counts["control_changed"] == int(case == "unstable")
    assert not report["adoption_verified"] and report["retained_version"] == "actor-v1"
    assert "Never copy provider" not in json.dumps(report)
    if case == "missing_receipt":
        assert shadow["cloud_calls"]["unconfirmed"] == 1
        assert report["cloud_calls"]["unconfirmed"] == 0
    if case == "missing_frame":
        assert shadow["excluded"]["missing"] == 1 and not shadow["cloud_calls"]["requests"]
    if case == "one_bad_arm":
        assert shadow["cloud_calls"]["errors"]["timeout"] == 1
    future = shadow["vote_futures"]
    assert future["cases"] == int(case == "towards")
    assert future["unverified"] == int(case == "missing_point")
    contexts = shadow["vote_contexts"]
    assert sum(row["target_gain"] for row in contexts) == counts["stable_changed"]
    assert all(row["role"] == "Seer" and not row["target_loss"] and not row["target_same"] for row in contexts)
    for key in ("unverified", "favored_advice", "favored_control", "reaction_tested", "reaction_sensitive"):
        assert sum(row[key] for row in contexts) == future[key]
    if case == "truncated":
        assert shadow["issues_by_arm"] == {"hidden": {"truncated": 1}}
    assert future["runs"] == 3 * future["cases"]
    assert future["runs"] == future["favored_advice"] + future["favored_control"] + future["same_winner"]
    assert future["changed_exile"] <= future["runs"]


def test_postgame_continuation_uses_the_acting_camp_and_never_the_real_winner():
    from scripts.experiments.track_c_learned import vote_future_summary

    cases = [{"village_to_wolf": 2, "wolf_to_village": 0, "runs": 3, "changed_exile": 3, "later_attack_changes": 2}]
    village = vote_future_summary(cases, "village")
    wolves = vote_future_summary(cases, "wolf")
    assert village["favored_advice"] == wolves["favored_control"] == 2
    assert village["favored_control"] == wolves["favored_advice"] == 0
    assert village["same_winner"] == wolves["same_winner"] == 1


def test_natural_reply_replays_measure_direct_answers_not_identical_words(tmp_path, monkeypatch):
    from backend.domains.werewolf.lessons import advice_for

    speakers = []
    replies = []

    def complete(client, messages, **params):
        result = _fake(client, messages, **params)
        text = messages[1]["content"]
        if not text.startswith("AIWEREWOLF_HARNESS_DECISION\n"):
            return result
        payload = json.loads(text.partition("\n")[2])
        ctx = payload["decision_context"]
        if ctx["situation"]["phase"] != "DAY_SPEECH" or ctx["situation"]["day"] != 1:
            return result
        if payload.get("reply_to"):
            replies.append(payload["reply_to"]["seq"])
            line = (
                "因为没人交代改变判断的理由，所以我坚持先听解释再考虑改票。"
                if ctx["external_knowledge"]
                else "我坚持先听解释再考虑改票，因为大家没说清为什么改变判断。"
            )
            speakers.clear()
        else:
            seat = ctx["identity"]["seat"]
            line = f"{speakers[0]}号，你为什么坚持先听解释再考虑改票？" if speakers else "我打算先听解释再考虑改票。"
            speakers.append(seat)
        result["choices"][0]["message"]["content"] = json.dumps({"option_id": "talk", "response": {"speech": line}})
        return result

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    tips, sources = snapshot()
    tips = {role: {"DAY_SPEECH": [advice_for("DAY_SPEECH", role, "talk", dialogue_mode="reply")]} for role in tips}
    report = experiment.run(_route(tmp_path, shadow_decisions=2), tips, sources)
    shadow = report["advice_shadow"]
    assert len(replies) == 5
    assert shadow["by_check"]["direct_reply"]["stable"] == 1
    assert shadow["totals"]["directional"] == 1
    assert shadow["totals"]["changed"] == shadow["totals"]["towards"] == 0


def test_a_changed_action_space_is_never_resampled(tmp_path, monkeypatch):
    from scripts.experiments.ballot_futures import BallotStudy

    play = BallotStudy.play

    def mutate_saved_options(game):
        state = play(game)
        for row in state.decision_records:
            if row.phase == "DAY_VOTE":
                row.metadata["candidate_actions"] = []
        return state

    monkeypatch.setattr(BallotStudy, "play", mutate_saved_options)
    monkeypatch.setattr(DeepSeekClient, "complete", _fake)
    report = experiment.run(_route(tmp_path, shadow_decisions=3), *snapshot())
    shadow = report["advice_shadow"]
    assert shadow["excluded"]["unverified"] > 0
    assert not shadow["totals"]["calls"]


def test_cloud_budget_covers_each_complete_call_once_across_two_games_and_replays(tmp_path, monkeypatch):
    from scripts.experiments.track_b_model_pair import CloudPacer

    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-shadow-test")
    monkeypatch.setattr(DeepSeekClient, "complete", _fake)
    budgets = []

    def record(self, client, messages, **params):
        budgets.append(self)
        return client.complete(messages, **params)

    monkeypatch.setattr(CloudPacer, "complete", record)
    opts = options(
        tmp_path,
        siliconflow=True,
        model="Qwen/Qwen2.5-7B-Instruct",
        model_revision="test",
        cloud_tpm=43500,
        shadow_decisions=3,
    )
    result = experiment.run(opts, *snapshot())
    official, replays = result["cloud_calls"]["requests"], result["advice_shadow"]["cloud_calls"]["requests"]
    assert official > 0 and replays > 0
    assert len(budgets) == official + replays and len(set(budgets)) == 1
    assert result["conditions"]["cloud_tpm"] == budgets[0].tpm == 43500
    opts.cloud_tpm = 43000
    with pytest.raises(ValueError):
        experiment.run(opts, *snapshot())
    assert len(budgets) == official + replays
