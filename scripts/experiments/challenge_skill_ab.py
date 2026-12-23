"""Run paired full matches with the public challenge skill off and on."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import Any

COUNT_METRICS = (
    "speech_turns",
    "eligible_turns",
    "skill_loads",
    "fallback_turns",
    "scored_turns",
    "evidence_checked",
    "evidence_passed",
    "challenges",
    "anchored_challenges",
    "replies",
    "direct_replies",
    "position_updates",
)
QUALITY_METRICS = (
    "scoring_coverage",
    "mean_dialogue_score",
    "mean_challenge_score",
    "mean_reply_score",
    "mean_topic_overlap",
)


def _run_match(seed: int, enabled: bool, args: argparse.Namespace) -> tuple[tuple, dict[str, Any]]:
    from sqlalchemy import select

    from backend.application.matches.executor import build_game
    from backend.db.database import SessionLocal
    from backend.db.models import AgentDecision
    from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
    from backend.engine.models import EventType
    from backend.eval.dialogue_summary import DISCUSSION_PHASES
    from backend.eval.dialogue_summary import summarize_discussion
    from backend.eval.per_step_scorer import PerStepScorer
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_scoring_inputs
    from backend.eval.post_game import build_speech_acts_from_decisions

    game = build_game(
        seed=seed,
        player_count=args.players,
        day_reply_enabled=True,
        llm_config={
            "provider": args.provider,
            "model": args.model,
            "model_pool": [],
            "harness_mode": args.harness_mode,
            # The original experiment measures forced skill loading, not voluntary tool use.
            "decision_policy": "assisted-v1",
            "challenge_skill_enabled": enabled,
        },
    )
    lineup = tuple((p.seat, p.role.value, p.model_name, p.persona) for p in game.state.players)
    game.pace_phases = False
    state = game.play()
    finish = next((event for event in reversed(state.events) if event.type == EventType.GAME_END), None)
    if state.winner is None or finish is None:
        raise RuntimeError("Match did not reach GAME_END")

    with SessionLocal() as session:
        rows = list(
            session.scalars(
                select(AgentDecision)
                .where(AgentDecision.game_id == state.id)
                .order_by(AgentDecision.day, AgentDecision.created_at, AgentDecision.id)
            )
        )
    if not rows or {row.id for row in rows} != {row.id for row in state.decision_records}:
        raise RuntimeError("Persisted decisions did not match the engine audit")
    decisions = build_scoring_inputs(rows, state)
    scores = PerStepScorer().score_all(decisions, _build_state_dict(state), build_speech_acts_from_decisions(decisions))
    for row in state.decision_records:
        loaded = CHALLENGE_SKILL in row.metadata.get("harness_loaded_skills", ())
        if loaded and (not enabled or row.phase not in DISCUSSION_PHASES):
            raise RuntimeError("Challenge skill was loaded outside the permitted experiment arm and phase")

    phases = summarize_discussion([(s.phase, s.action_type, s.metadata) for s in scores])["debate_phases"]
    return lineup, {
        "winner": state.winner.value,
        "reached_day_limit": finish.payload.get("reason") == "max_days_reached",
        "days": state.day,
        "decision_count": len(rows),
        "invalid_decisions": sum(not row.is_valid for row in rows),
        "fallback_decisions": sum(row.fallback_used for row in state.decision_records),
        "phases": phases,
    }


def paired_summary(pairs: list[dict]) -> dict[str, Any]:
    from backend.eval.dialogue_summary import DISCUSSION_PHASES

    summary: dict[str, Any] = {
        "winner_transitions": dict(Counter(f"{pair['off']['winner']}->{pair['on']['winner']}" for pair in pairs)),
        "phases": {},
    }
    for phase in DISCUSSION_PHASES:
        phase_pairs = [(pair["off"]["phases"][phase], pair["on"]["phases"][phase]) for pair in pairs]
        phase_summary: dict[str, Any] = {
            "active_pairs": sum(bool(off["speech_turns"] or on["speech_turns"]) for off, on in phase_pairs)
        }
        for metric in COUNT_METRICS:
            phase_summary[metric] = {
                "off_total": sum(off[metric] for off, _ in phase_pairs),
                "on_total": sum(on[metric] for _, on in phase_pairs),
            }
        for metric in QUALITY_METRICS:
            deltas = [
                on[metric] - off[metric]
                for off, on in phase_pairs
                if off[metric] is not None and on[metric] is not None
            ]
            phase_summary[metric] = {
                "off_sample_pairs": sum(off[metric] is not None for off, _ in phase_pairs),
                "on_sample_pairs": sum(on[metric] is not None for _, on in phase_pairs),
                "comparable_pairs": len(deltas),
                "mean_on_minus_off": round(mean(deltas), 4) if deltas else None,
            }
        summary["phases"][phase] = phase_summary
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", required=True, type=int, nargs="+", help="distinct seeds for the paired matches")
    parser.add_argument("--players", type=int, choices=range(7, 13), default=9)
    parser.add_argument("--harness-mode", choices=("direct", "agentic"), default="direct")
    parser.add_argument(
        "--provider", default="fake", help="fake runs offline. Other providers use exported credentials"
    )
    parser.add_argument("--model", help="explicit model name (required for a real provider)")
    args = parser.parse_args(argv)
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("--seeds must be distinct")
    args.provider = args.provider.strip().lower()
    if not args.provider:
        parser.error("--provider must be non-empty")
    if args.provider != "fake" and not (args.model or "").strip():
        parser.error("--model is required for a real provider")
    if "backend.db.database" in sys.modules:
        parser.error("run this experiment in a fresh process using python -m")

    logging.disable(logging.CRITICAL)
    pairs = []
    with TemporaryDirectory(prefix="werewolf-challenge-ab-") as directory:
        os.environ.update(
            AIWEREWOLF_SKIP_DOTENV="true",
            DATABASE_URL="",
            AIWEREWOLF_DB_URL="",
            AIWEREWOLF_SQLITE_PATH=str(Path(directory) / "experiment.db"),
            REQUIRE_DB="false",
            AUTO_MIGRATE="true",
            SERVICE_EVENT_LOG="",
            _TEST_ALLOW_FAKE_LLM="true" if args.provider == "fake" else "false",
        )
        from backend.db.database import engine
        from backend.eval.dialogue_quality import DIALOGUE_RUBRIC

        try:
            for index, seed in enumerate(args.seeds):
                # Reverse the order every other pair to reduce model timing bias.
                arms = (False, True) if index % 2 == 0 else (True, False)
                lineup_first, first = _run_match(seed, arms[0], args)
                lineup_second, second = _run_match(seed, arms[1], args)
                if lineup_first != lineup_second:
                    raise RuntimeError("Paired seats, roles, models or personas differed")
                off, on = (first, second) if not arms[0] else (second, first)
                pairs.append({"seed": seed, "off": off, "on": on})
        except Exception as exc:
            # Provider exception messages may contain request details or credentials.
            parser.exit(1, f"Experiment failed for seed {seed} ({type(exc).__name__}). No report generated.\n")
        finally:
            engine.dispose()

    print(
        json.dumps(
            {
                "schema_version": 1,
                "decision_policy": "assisted-v1",
                "rubric": DIALOGUE_RUBRIC,
                "provider": args.provider,
                "model": args.model or "fake-llm",
                "harness_mode": args.harness_mode,
                "players": args.players,
                "pair_count": len(pairs),
                "summary": paired_summary(pairs),
                "pairs": pairs,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
