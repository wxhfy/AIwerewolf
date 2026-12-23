"""Offline Track C league. The real engine is used without a database or provider."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSelection
from backend.agent_harness import HarnessStep
from backend.eval.duel import BASELINE
from backend.eval.duel import CANDIDATE
from backend.eval.duel import DuelPlanner
from backend.eval.duel import direct_summary
from backend.eval.duel import verdict


def request(kind="wolf_team_vote", role="Werewolf", proposals=(2,)):
    return SimpleNamespace(
        decision_point=SimpleNamespace(kind="werewolf." + kind),
        domain_metadata={"role": role},
        information_state=SimpleNamespace(
            visible_history=(),
            private_memory=({},),
            observation={
                "pack_proposals": [{"target_seat": seat} for seat in proposals],
                "players": [{"seat": i, "id": f"p{i}"} for i in (1, 2, 3)],
            },
        ),
        action_space=SimpleNamespace(
            options=tuple(ActionOption(f"o{i}", "attack", {"target_id": f"p{i}"}) for i in (1, 2))
        ),
    )


def pick(req, version=CANDIDATE, **metadata):
    req.domain_metadata.setdefault("strategy_version", version)
    model = SimpleNamespace(next_step=lambda *_: HarnessStep.select_action(ActionSelection("o1", metadata=metadata)))
    return DuelPlanner(model, version).next_step(req, None).action_selection


def test_version_is_the_only_intervention_and_respects_legal_set():
    assert pick(request(), BASELINE).option_id == "o1"
    assert pick(request()).option_id == "o2"
    assert pick(request(proposals=(3,))).option_id == "o1"
    assert pick(request(proposals=(1, 2))).option_id == "o1"
    assert pick(request(role="Villager")).option_id == "o1"
    assert pick(request(), fallback_used=True).option_id == "o1"


def test_only_confirmed_private_checks_can_drive_seer_vote():
    req = request("vote", "Seer")
    req.information_state.visible_history = (
        {"type": "CHAT_MESSAGE", "payload": {"kind": "seer_result", "target_id": "p2", "is_wolf": True}},
    )
    assert pick(req).option_id == "o1"
    req.information_state.visible_history = (
        {"type": "PRIVATE_INFO", "payload": {"kind": "seer_result", "target_id": "p2", "is_wolf": True}},
    )
    assert pick(req).option_id == "o1"
    check = req.information_state.visible_history[0]
    req.information_state.visible_history = (dict(check, visibility="public"),)
    assert pick(req).option_id == "o1"
    req.information_state.visible_history = (dict(check, visibility="private"),)
    assert pick(req).option_id == "o2"
    req.domain_metadata["role"] = "Villager"
    assert pick(req).option_id == "o1"


def direct_games(sweeps=0):
    return [
        {
            "seed": seed,
            "lineup": str(seed),
            "candidate_camp": camp,
            "winner": camp if seed < sweeps else "wolf",
        }
        for seed in range(10)
        for camp in ("village", "wolf")
    ]


def test_splits_are_not_independent_seed_wins():
    result = direct_summary(direct_games())
    assert result["wins"] == 10 and result["split_pairs"] == 10
    assert result["paired_sign_p"] == 1 and result["win_rate_ci95"][0] < 0.5 < result["win_rate_ci95"][1]
    assert direct_summary(direct_games(5))["paired_sign_p"] == pytest.approx(0.0625)
    assert direct_summary(direct_games(10))["paired_sign_p"] == pytest.approx(2 / 1024)


@pytest.mark.parametrize("field", ["lineup", "candidate_camp", "seed", "winner"])
def test_reject_mismatched_pairs(field):
    games = direct_games()
    games[1][field] = games[0][field] if field == "candidate_camp" else "bad"
    with pytest.raises(ValueError):
        direct_summary(games)


def test_even_a_perfect_simulation_is_never_promoted():
    perfect = direct_summary(direct_games(10))
    assert verdict(perfect, "promoted", simulated=True, adopted=10, unsafe=False) == "needs_more_trials"
    assert verdict(perfect, "promoted", simulated=False, adopted=0, unsafe=False) == "needs_more_trials"
    assert verdict(perfect, "promoted", simulated=False, adopted=10, unsafe=True) == "rolled_back"
    assert verdict(perfect, "rolled_back", simulated=False, adopted=10, unsafe=False) == "rolled_back"


def test_real_engine_smoke_is_reproducible_and_distinct_from_model_evidence():
    cmd = [sys.executable, "-m", "scripts.experiments.track_c_duel", "--stage", "direct", "--pairs", "1"]
    first, second = (json.loads(subprocess.check_output(cmd, text=True)) for _ in range(2))
    assert first["decision_policy"] == "table-bot"
    assert first == second
    assert first["simulated"] and first["status"] == "needs_more_trials"
    games = first["direct"]["games"]
    assert len(games) == 2 and games[0]["lineup"] == games[1]["lineup"]
    assert {g["candidate_camp"] for g in games} == {"village", "wolf"}
    assert all(g["decisions"] and g["invalid_action_count"] == 0 for g in games)
    assert "raw_text" not in json.dumps(first)
    assert first["direct"]["totals"]["model_decisions"] == 0
    assert first["direct"]["totals"]["adopted"] == 1
    assert games[1]["changes"][0]["event_seq"] > 0


def test_harness_selection_without_execution_cannot_count_as_adopted():
    from scripts.experiments.track_c_duel import _adoption_event

    row = SimpleNamespace(
        is_valid=True,
        fallback_used=False,
        metadata={"harness_option_id": "attack:4"},
        parsed_action={"action_type": "attack", "target_id": "4"},
    )
    event = SimpleNamespace(seq=3, payload={"agent_fallback": False})
    assert _adoption_event(row, "attack:4", [], {"a": event}) is None
    assert _adoption_event(row, "attack:4", ["a"], {"a": event}) == 3
    row.parsed_action["target_id"] = "2"
    assert _adoption_event(row, "attack:4", ["a"], {"a": event}) is None


def test_only_explicit_loopback_model_is_available():
    from scripts.experiments.track_c_duel import _config
    from scripts.experiments.track_c_duel import main

    with pytest.raises(SystemExit):
        main(["--local-port", "8123"])
    with pytest.raises(SystemExit):
        main(["--model", "abc"])
    assert (
        _config(SimpleNamespace(local_port=8123, model="abc", context_tokens=5000))["base_url"]
        == "http://127.0.0.1:8123/v1"
    )


def test_stale_actor_version_is_rejected_before_model_call():
    req = request()
    req.domain_metadata["strategy_version"] = BASELINE
    with pytest.raises(ValueError):
        pick(req)


def test_local_route_keeps_actor_versions_and_excludes_fallback(monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient
    from scripts.experiments.track_c_duel import _match

    # Use an in-memory double to check provider routing without any HTTP call.
    def complete(client, messages, **kwargs):
        assert client.base_url == "http://127.0.0.1:8123/v1"
        assert client.model == "test-model"
        return FakeLLMClient().complete(messages, **kwargs)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    args = SimpleNamespace(players=7, local_port=8123, model="test-model", context_tokens=6000)
    _, game = _match(args, 101, "wolf")
    assert game["model_decisions"] == game["decisions"] > 0

    def unavailable(*args, **kwargs):
        raise ConnectionError("deliberately unavailable")

    monkeypatch.setattr(DeepSeekClient, "complete", unavailable)
    with pytest.raises(RuntimeError, match="No model-backed"):
        _match(args, 101, "wolf")


def test_checkpoint_reuses_finished_games_and_rejects_mixed_or_corrupt_inputs(tmp_path, monkeypatch):
    from scripts.experiments import track_c_duel as duel

    args = SimpleNamespace(
        players=7,
        seed=41,
        pairs=1,
        stage="direct",
        model=None,
        context_tokens=6000,
        local_port=None,
        checkpoint=tmp_path,
        model_revision=None,
    )
    original = duel._match
    calls = []

    def recorded(args, seed, arm):
        calls.append((seed, arm))
        return original(args, seed, arm)

    monkeypatch.setattr(duel, "_match", recorded)
    a = duel._run(args)
    paths = sorted(tmp_path.glob("*.json"))
    assert len(paths) == 2
    assert not any(k in paths[0].read_text() for k in ("raw_text", "reasoning", "persona_name", "api_key"))
    paths[1].unlink()
    assert duel._run(args) == a
    assert len(calls) == 3
    args.players = 8
    with pytest.raises(ValueError, match="different"):
        duel._run(args)
    args.players = 7
    data = json.loads(paths[0].read_text())
    data["game"]["decisions"] += 1
    paths[0].write_text(json.dumps(data))
    with pytest.raises(ValueError, match="corrupt"):
        duel._run(args)
    assert len(calls) == 3


@pytest.mark.parametrize(
    ("relative_path", "port", "invalidated"),
    [
        ("configs/cognitive_memory.yaml", None, True),
        ("configs/cognitive_memory.yaml", 8123, True),
        ("backend/domains/werewolf/table_lines.json", None, True),
        ("backend/domains/werewolf/table_roleplay.json", None, True),
        ("backend/domains/werewolf/table_lines.json", 8123, False),
        ("backend/domains/werewolf/table_roleplay.json", 8123, False),
    ],
)
def test_checkpoint_fingerprint_tracks_assets_used_by_planner(monkeypatch, relative_path, port, invalidated):
    from scripts.experiments import track_c_duel as duel

    args = SimpleNamespace(local_port=port)
    before = duel._fingerprint(args)
    original = Path.read_bytes

    def changed(path):
        data = original(path)
        return data + b"\n" if path.as_posix().endswith(relative_path) else data

    monkeypatch.setattr(Path, "read_bytes", changed)
    assert (duel._fingerprint(args) != before) is invalidated


def test_fallback_trace_only_exposes_categories_not_payload():
    from scripts.experiments.track_c_duel import _fallback_trace

    broken = SimpleNamespace(
        day=1,
        phase="DAY_SHERIFF_CLOSING",
        player_id="3",
        fallback_used=True,
        metadata={
            "repair_error": "Missing response fields: private-payload",
            "fallback_error": "ActionValidationError: Missing response fields: private-payload",
        },
    )
    missing = SimpleNamespace(day=2, phase="DAY_VOTE", player_id="4", fallback_used=True, metadata={})
    trace = _fallback_trace([broken, SimpleNamespace(fallback_used=False), missing])
    assert trace == [
        {"day": 1, "phase": "DAY_SHERIFF_CLOSING", "seat": 3, "initial": "missing_field", "final": "missing_field"},
        {"day": 2, "phase": "DAY_VOTE", "seat": 4, "initial": None, "final": None},
    ]
    broken.metadata["fallback_error"] = "unknown private-payload"
    assert _fallback_trace([broken])[0]["final"] == "other"


def test_checkpoint_restores_scored_games_for_paired_comparison(tmp_path):
    from backend.eval.evolution import TournamentRunner
    from backend.eval.types import GameMetrics
    from scripts.experiments import track_c_duel as duel

    args = SimpleNamespace(players=7, local_port=None, checkpoint=tmp_path)
    fresh, _ = duel._recorded_match(args, 111, "baseline", "fixture")
    restored, _ = duel._recorded_match(args, 111, "baseline", "fixture")
    comparison = TournamentRunner().compare_paired_seed_results([fresh], [restored], target_role="Werewolf")
    assert comparison.mean_deltas["target_role_avg_score_delta"] == 0
    assert type(fresh) is type(restored) is GameMetrics
    assert restored.metadata["score_version"] == fresh.metadata["score_version"]
    assert restored.metadata["decision_count"] == fresh.metadata["decision_count"] > 0
    assert restored.metadata["llm_decision_count"] == fresh.metadata["llm_decision_count"] == 0


def test_role_deck_overlap_is_rejected_before_any_model_call(monkeypatch):
    from scripts.experiments import track_c_duel as duel

    args = SimpleNamespace(
        seed=32, pairs=10, stage="all", players=7, local_port=None, model_revision=None, checkpoint=None
    )
    # 40 与 44 号种子在七人局发出同一套牌，即使角色名称不同也不能重复计样。
    monkeypatch.setattr(duel, "_recorded_match", lambda *args: pytest.fail("unexpected model work"))
    with pytest.raises(ValueError, match="duplicate evaluation lineup"):
        duel._run(args)


def test_seer_and_wolf_holdouts_share_control_but_require_separate_adoption(monkeypatch):
    from scripts.experiments import track_c_duel as duel
    from tests.test_track_c_evolution import _metrics

    args = SimpleNamespace(
        seed=101,
        pairs=10,
        stage="all",
        players=7,
        local_port=8123,
        model="test",
        context_tokens=6000,
        model_revision=None,
        checkpoint=None,
    )
    calls = []

    def run(args, seed, arm, fingerprint):
        calls.append((seed, arm))
        control = arm == "baseline"
        metric = _metrics(arm, 50 if control else 70, 0.3 if control else 0.6)
        metric.game_id = f"{seed}-{arm}"
        metric.metadata.update(tournament_seed=seed, score_version="v5", decision_count=1, llm_decision_count=1)
        from dataclasses import replace

        metric.player_scores.append(replace(metric.player_scores[0], role="Werewolf", alignment="wolf", player_id="p2"))
        applied = int(not control and not (missing_seer_evidence and arm == "Seer"))
        return metric, {
            **dict.fromkeys(duel._totals([]), 0),
            "decisions": 1,
            "model_decisions": 1,
            "interventions": applied,
            "adopted": applied,
            "winner": arm if arm in ("village", "wolf") else "wolf",
            "arm": arm,
            "seed": seed,
            "lineup": f"lineup-{seed}",
        }

    monkeypatch.setattr(duel, "_recorded_match", run)
    for missing_seer_evidence in (True, False):
        calls.clear()
        report = duel._run(args)
        assert len(calls) == len(set(calls)) == 80
        assert report["held_out_lineups"] == 30
        for key, role in (("regression", "Werewolf"), ("seer_regression", "Seer")):
            result = report[key]
            assert result["role"] == role
            assert result["comparison"]["num_seeds"] == 20
            assert result["policy_diagnostic_only"]["status"] == "promoted"
            assert {g["arm"] for g in result["games"]} == {"baseline", role}
        assert report["status"] == ("needs_more_trials" if missing_seer_evidence else "promoted")
