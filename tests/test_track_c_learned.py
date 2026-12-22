"""Same planner and roster, only a frozen, phase-specific advice snapshot changes."""

import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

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
    assert result["vote_preview"]["votes"] == sum(g["vote_preview"]["votes"] for g in (a, b)) > 0
    assert result["vote_preview"]["unrecorded"] == 0
    # Seed 901 includes a sheriff election and a single eligible exile vote in each arm.
    votes = result["seer_votes"]
    for group in ("baseline", "prompted"):
        proxy = result["advice_alignment"]["checked_vote"][group]
        assert proxy["eligible"] == proxy["aligned"] == 1
        assert proxy["alignment_rate"] == 1.0
        assert sum(g["advice_alignment"]["checked_vote"][group]["aligned"] for g in (a, b)) == 1
    for group in ("baseline", "prompted"):
        assert votes[group]["opportunities"] == votes[group]["hit"] == 1
        assert sum(g["seer_votes"][group]["hit"] for g in (a, b)) == 1
    assert not result["adoption_verified"] and not result["regression_completed"]
    assert all(
        s not in json.dumps(result, ensure_ascii=False)
        for s in ("核对目标", "raw_output", "reasoning", "persona", "target_id", "private_events", "seer_result")
    )
    sent.clear()
    assert experiment.run(opts, *snapshot()) == result and not sent


def test_simulation_cannot_promote_and_resume_rejects_changes(tmp_path):
    from scripts.experiments import track_c_learned as experiment

    opts = options(tmp_path)
    tips, stats = snapshot()
    report = experiment.run(opts, tips, stats)
    assert report["simulated"] and report["status"] == "needs_more_trials"
    assert all(g["exits"] for g in report["games"])
    expected = {}
    for game in report["games"]:
        for key, count in game["exits"].items():
            expected[key] = expected.get(key, 0) + count
    assert report["balance"]["exits"] == expected
    assert report["totals"]["tips_in_prompt"] == 0 < report["totals"]["tips_requested"]
    assert not any(v["opportunities"] for v in report["seer_votes"].values())
    with pytest.raises(ValueError, match="different"):
        experiment.run(opts, tips, dict(stats, source_fingerprint="new"))
    with pytest.raises(ValueError, match="different"):
        experiment.run(opts, {"Villager": tips["Villager"]}, stats)
    path = tmp_path / "901-wolf.json"
    path.write_text(path.read_text().replace('"seed": 901', '"seed": 999'))
    with pytest.raises(ValueError, match="checksum"):
        experiment.run(opts, tips, stats)


@pytest.fixture
def ballot():
    from backend.engine.models import EventType
    from backend.engine.models import GameEvent
    from backend.engine.models import Phase
    from backend.engine.models import Role
    from scripts.experiments.track_c_learned import VERSION

    actor = SimpleNamespace(id="seer", name="玩家", is_ai=True, role=Role.SEER)
    check = GameEvent.create(
        seq=1,
        day=1,
        phase=Phase.NIGHT_SEER_ACTION,
        type=EventType.PRIVATE_INFO,
        visibility="private",
        visible_to=[actor.id],
        payload={"kind": "seer_result", "target_id": "wolf", "is_wolf": True},
    )
    vote = GameEvent.create(
        seq=2,
        day=1,
        phase=Phase.DAY_VOTE,
        type=EventType.VOTE_CAST,
        visibility="public",
        payload={"voter_id": actor.id, "target_id": "other"},
    )
    meta = {"strategy_version": VERSION, "cross_episode_tips": 1, "context_budget": {"cross_episode_tips_in_prompt": 1}}
    row = SimpleNamespace(
        id="a",
        day=1,
        phase="DAY_VOTE",
        player_id=actor.id,
        request="VOTE",
        is_valid=True,
        model_name="test",
        provider="deepseek",
        fallback_used=False,
        metadata=meta,
        observation={
            "player_id": actor.id,
            "private_events": [check.to_dict()],
            "legal_targets": [{"id": "other", "alive": True}, {"id": "wolf", "alive": True}],
        },
        parsed_action={"action_type": "vote", "target_id": "other", "metadata": meta},
    )
    return SimpleNamespace(players=[actor], events=[check, vote], decision_records=[row])


@pytest.mark.parametrize(
    ("flag", "result"),
    [
        ("policy_overridden", "overridden"),
        ("repair_used", "repaired"),
        ("syntax_recovered", "repaired"),
    ],
)
def test_interventions_never_count_as_clean_model_hits(ballot, flag, result):
    from scripts.experiments.track_c_learned import _seer_votes

    row = ballot.decision_records[0]
    row.metadata[flag] = True
    row.parsed_action["target_id"] = ballot.events[-1].payload["target_id"] = "wolf"
    counts = _seer_votes(ballot, "test")["prompted"]
    assert counts["opportunities"] == counts[result] == 1
    assert counts["hit"] == counts["miss"] == 0


def test_trimmed_or_absent_advice_is_never_a_prompted_miss(ballot):
    from scripts.experiments.track_c_learned import _seer_votes

    meta = ballot.decision_records[0].metadata
    assert _seer_votes(ballot, "test")["prompted"]["miss"] == 1
    meta["context_budget"].clear()
    assert _seer_votes(ballot, "test")["trimmed"]["miss"] == 1
    meta["cross_episode_tips"] = 0
    assert _seer_votes(ballot, "test")["not_offered"]["miss"] == 1


def test_filtered_first_round_does_not_obscure_executed_runoff(ballot):
    from scripts.experiments.track_c_learned import _seer_votes

    first = ballot.decision_records[0]
    runoff = deepcopy(first)
    first.fallback_used = True
    runoff.id = "b"
    runoff.parsed_action["target_id"] = "wolf"
    ballot.decision_records.append(runoff)
    vote = ballot.events[-1]
    ballot.events.append(
        replace(vote, id="runoff", seq=3, payload=dict(vote.payload, target_id="wolf", is_pk_vote=True))
    )
    counts = _seer_votes(ballot, "test")["prompted"]
    assert counts["opportunities"] == counts["hit"] == 1
    assert counts["unverified"] == counts["miss"] == 0


def test_missing_private_record_is_not_proof_of_no_legal_target(ballot):
    from scripts.experiments.track_c_learned import _seer_votes

    ballot.decision_records[0].observation.pop("private_events")
    counts = _seer_votes(ballot, "test")["prompted"]
    assert counts["unverified"] == 1
    assert counts["no_target"] == counts["opportunities"] == 0


@pytest.mark.parametrize("case", ["dead", "outside_pk", "later", "other_seer", "unconfirmed", "unmatched", "fallback"])
def test_only_prior_personal_legal_checks_and_executed_votes_count(ballot, case):
    from scripts.experiments.track_c_learned import _seer_votes

    check, vote = ballot.events
    row = ballot.decision_records[0]
    if case == "dead":
        row.observation["legal_targets"][-1]["alive"] = False
    elif case == "outside_pk":
        vote.payload["is_pk_vote"] = True
        row.observation["legal_targets"].pop()
    elif case == "later":
        check.seq = 3
    elif case == "other_seer":
        check.visible_to = ["other"]
    elif case == "unconfirmed":
        check.payload["is_wolf"] = "yes"
    elif case == "unmatched":
        vote.payload["target_id"] = "wolf"
    else:
        row.fallback_used = True
    counts = _seer_votes(ballot, "test")["prompted"]
    assert counts["opportunities"] == counts["miss"] == counts["hit"] == 0
    if case in {"dead", "outside_pk"}:
        assert counts["no_target"] == 1
    if case == "unmatched":
        assert counts["unverified"] == 1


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
    stages = calls["by_stage"]
    assert len(stages) == len({(s["phase"], s["kind"], s["stage"]) for s in stages})
    assert sum(s["completed"] for s in stages) == calls["completed"]
    assert calls["truncated"] == calls["affected_decisions"] == calls["missing_receipts"] == 0
    assert all("fixture-trial-key" not in p.read_text() for p in tmp_path.iterdir())
