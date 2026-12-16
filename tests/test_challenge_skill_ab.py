"""Paired skill experiments must be isolated, comparable and safe to report."""

import json
import os
import subprocess
import sys

import pytest

from backend.eval.dialogue_summary import DISCUSSION_PHASES
from backend.eval.dialogue_summary import summarize_phase
from backend.eval.per_step_scorer import PerStepScorer
from scripts.experiments.challenge_skill_ab import main
from scripts.experiments.challenge_skill_ab import paired_summary


@pytest.mark.parametrize(
    "args", [["--seeds", "7", "7"], ["--seeds", "1.5"], ["--seeds", "7", "--provider", "deepseek"]]
)
def test_bad_arguments_rejected_before_running_matches(args):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("mode", ["direct", "agentic"])
def test_paired_cli_runs_full_games_without_using_existing_database_or_disclosing_speech(tmp_path, mode):
    existing_db = tmp_path / "original.db"
    existing_db.write_text("do not touch")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.experiments.challenge_skill_ab", "--seeds", "7", "--harness-mode", mode],
        env={
            **os.environ,
            "AIWEREWOLF_SQLITE_PATH": str(existing_db),
            "DATABASE_URL": "invalid://must-not-connect",
            "AIWEREWOLF_DB_URL": "invalid://must-not-connect",
            "REQUIRE_DB": "true",
            "AUTO_MIGRATE": "false",
            "SERVICE_EVENT_LOG": str(tmp_path / "service.log"),
        },
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert existing_db.read_text() == "do not touch"
    assert not (tmp_path / "service.log").exists()
    report = json.loads(result.stdout)
    assert report["pair_count"] == 1
    assert report["pairs"][0]["seed"] == 7
    assert report["provider"] == "fake"
    assert report["harness_mode"] == mode
    off, on = report["pairs"][0]["off"], report["pairs"][0]["on"]
    assert off["decision_count"] == on["decision_count"] > 0
    assert on["winner"] == off["winner"] in {"wolf", "village"}
    assert on["fallback_decisions"] == off["fallback_decisions"] == 0
    assert on["invalid_decisions"] == off["invalid_decisions"] == 0
    assert sum(phase["skill_loads"] for phase in off["phases"].values()) == 0
    assert on["phases"]["DAY_SPEECH"]["skill_loads"] == on["phases"]["DAY_SPEECH"]["speech_turns"] > 0
    assert "raw_text" not in result.stdout
    assert "player_id" not in result.stdout
    assert "observation" not in result.stdout
    assert "speech" not in result.stdout.replace("speech_turns", "")
    assert "我想" not in result.stdout
    assert set(report["summary"]["phases"]) == set(DISCUSSION_PHASES)
    assert report["summary"]["phases"]["DAY_SPEECH"]["mean_dialogue_score"]["comparable_pairs"] == 0
    assert report["summary"]["phases"]["DAY_SPEECH"]["mean_dialogue_score"]["mean_on_minus_off"] is None


def _reply(text, *, blocked=False):
    decision = {
        "id": "answer",
        "action_type": "talk",
        "day": 1,
        "phase": "DAY_SPEECH",
        "player_id": "b",
        "raw_text": text,
        "observation": {
            "player_id": "b",
            "players": [{"id": "a", "seat": 1}, {"id": "b", "seat": 2}],
            "public_events": [
                {
                    "type": "CHAT_MESSAGE",
                    "id": "q",
                    "seq": 1,
                    "day": 1,
                    "visibility": "public",
                    "payload": {"actor_id": "a", "speech": "二号，你为什么改票？"},
                }
            ],
        },
    }
    if blocked:
        decision["learning_block_reason"] = "speech_rewritten"
    scores = PerStepScorer().score_all([decision], {}, [])
    return summarize_phase([scores[0].metadata])


def test_phase_comparison_distinguishes_zero_from_missing_and_excludes_interventions():
    empty = summarize_phase([])
    evasive = _reply("我先听别人的意见。")
    direct = _reply("一号，因为票型变了，我坚持改票。")
    blocked = _reply("一号，因为票型变了，我坚持改票。", blocked=True)
    assert evasive["mean_reply_score"] == 0
    assert direct["direct_replies"] == direct["position_updates"] == 1
    assert direct["mean_reply_score"] > 0.8
    assert blocked["eligible_turns"] == 0
    assert blocked["mean_reply_score"] is None
    assert blocked["scoring_coverage"] == 0
    assert empty["scoring_coverage"] is None

    def arm(day_speech):
        phases = dict.fromkeys(DISCUSSION_PHASES, empty)
        phases["DAY_SPEECH"] = day_speech
        return {"phases": phases, "winner": "wolf"}

    summary = paired_summary([{"off": arm(evasive), "on": arm(direct)}, {"off": arm(direct), "on": arm(blocked)}])
    speech = summary["phases"]["DAY_SPEECH"]
    assert speech["mean_reply_score"] == {
        "off_sample_pairs": 2,
        "on_sample_pairs": 1,
        "comparable_pairs": 1,
        "mean_on_minus_off": direct["mean_reply_score"],
    }
    assert speech["mean_challenge_score"]["mean_on_minus_off"] is None
    assert summary["phases"]["DAY_PK_SPEECH"]["active_pairs"] == 0
