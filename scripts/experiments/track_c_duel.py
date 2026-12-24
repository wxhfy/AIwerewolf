"""Play 10 mirrored duels and 20 disjoint wolf/seer regressions with a shared control.

Default: deterministic table bot. --local-port and --model opt into a running
OpenAI-compatible loopback model. JSON goes to stdout; no learning store writes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from tempfile import TemporaryDirectory


class TablePlanner:
    """Run the existing seat bot through the same validated action space as the model."""

    def __init__(self, seed: int, version: int = 6):
        self.version = version
        self.rng = random.Random(seed)

    def next_step(self, request, context):
        from backend.agent_harness import ActionSelection
        from backend.agent_harness import HarnessStep
        from backend.domains.werewolf.table_bot import choose_move

        view = request.information_state.observation
        proposals = view.get("pack_proposals") or []
        seats = {p["seat"]: p["id"] for p in view["players"]}
        proposal = seats.get(proposals[0]["target_seat"]) if proposals else None
        metadata = {**request.domain_metadata, "bot_version": self.version, "pack_proposal": proposal}
        options = [o for o in request.action_space.options if o.action_type != "witch_save_and_poison"]
        option, speech = choose_move(replace(request, domain_metadata=metadata), options, self.rng)
        response = {"speech": speech} if option.action_type == "talk" else {}
        return HarnessStep.select_action(ActionSelection(option.option_id, response, metadata={"simulated": True}))


def _config(args):
    config = {"model_pool": [], "temperature": 0, "tool_calling": False, "harness_mode": "direct"}
    if args.local_port is None:
        return {**config, "provider": "fake", "model": "table-bot-v6"}
    return {
        **config,
        "provider": "deepseek",
        "model": args.model,
        "base_url": f"http://127.0.0.1:{args.local_port}/v1",
        "api_key": "local",
        "max_retries": 0,
        "timeout": 90,
        "deadline_ms": 180_000,
        "context_input_tokens": args.context_tokens,
    }


def _adoption_event(row, recommended, refs, events):
    """Require the Track B join to a committed, non-fallback ballot or night vote."""
    action = row.parsed_action
    event = events.get(refs[0]) if len(refs) == 1 else None
    if (
        event is None
        or event.payload.get("agent_fallback")
        or not row.is_valid
        or row.fallback_used
        or row.metadata["harness_option_id"] != recommended
        or f"{action['action_type']}:{action['target_id']}" != recommended
    ):
        return None
    return event.seq


def _pack_effects(game, changes):
    """Replay each affected night once, freezing other votes and restoring all overrides together.

    IDs are seat numbers in this experiment. Keep only seats and event sequence numbers.
    This measures the immediate team target, not deaths or a counterfactual game outcome.
    """
    from backend.domains.werewolf.decision_adapter import pack_proposals

    rows = {(r.day, r.player_id): r for r in game.state.decision_records if r.request == "WOLF_TEAM_VOTE"}
    nights = {}
    for change in changes:
        if change["phase"] == "NIGHT_WOLF_ACTION" and change["adopted"]:
            nights.setdefault(change["day"], []).append(change)
    effects = []
    for day, overrides in nights.items():
        events = [
            e
            for e in game.state.events
            if e.day == day and e.phase.value == "NIGHT_WOLF_ACTION" and e.visibility == "private"
        ]
        ballots = [e for e in events if e.type.value == "NIGHT_ACTION" and e.payload.get("kind") == "wolf_attack_vote"]
        tallies = [e for e in events if e.type.value == "PRIVATE_INFO" and e.payload.get("kind") == "wolf_attack_tally"]
        by_actor = {e.payload["actor_id"]: e for e in ballots}
        votes = {actor: e.payload["target_id"] for actor, e in by_actor.items()}
        if (
            len(tallies) != 1
            or not ballots
            or len(by_actor) != len(ballots)
            or any(e.seq >= tallies[0].seq for e in ballots)
            or votes != tallies[0].payload.get("votes")
            or game._majority_target(votes) != tallies[0].payload.get("target_id")
        ):
            raise ValueError("Wolf tally disagrees with recorded votes")
        proposals, originals = {}, {}
        for change in overrides:
            actor = change["seat"]
            event = by_actor.get(actor)
            row = rows.get((day, actor))
            if (
                not row
                or actor in originals
                or not event
                or event.seq != change["event_seq"]
                or row.metadata["duel"]["original"] != change["original"]
                or row.metadata["duel"]["recommended"] != change["recommended"]
                or actor not in event.visible_to
                or event.payload.get("agent_fallback")
                or change["recommended"] != f"attack:{votes[actor]}"
            ):
                raise ValueError("Unverified wolf intervention")
            view = row.observation
            legal = {o.get("target_id") for o in row.candidate_actions}
            visible = pack_proposals(
                actor, day, row.phase, view["known_wolves"], view["players"], view["private_events"], legal
            )
            shown = {str(v["from_seat"]): str(v["target_seat"]) for v in visible}
            earlier = {pid: e for pid, e in by_actor.items() if e.seq < event.seq and actor in e.visible_to}
            refs = {
                (e["id"], e["seq"], e["payload"]["actor_id"], e["payload"]["target_id"])
                for e in view["private_events"]
                if actor in e["visible_to"]
                and e["day"] == day
                and e["phase"] == row.phase
                and e["type"] == "NIGHT_ACTION"
                and e["payload"].get("kind") == "wolf_attack_vote"
            }
            leaders = Counter(shown.values()).most_common(2)
            original = change["original"].removeprefix("attack:")
            if (
                view.get("player_id") != actor
                or shown != {pid: votes[pid] for pid in earlier}
                or refs != {(e.id, e.seq, pid, votes[pid]) for pid, e in earlier.items()}
                or not leaders
                or (len(leaders) > 1 and leaders[0][1] == leaders[1][1])
                or leaders[0][0] != votes[actor]
                or original not in legal
                or original == votes[actor]
            ):
                raise ValueError("Unverified wolf proposal or original choice")
            proposals[actor] = shown
            originals[actor] = original
        effects.append(
            {
                "day": day,
                "proposals": proposals,
                "originals": originals,
                "votes": votes,
                "vote_seqs": {pid: e.seq for pid, e in by_actor.items()},
                "tally_seq": tallies[0].seq,
                "target": tallies[0].payload["target_id"],
                "without_overrides": game._majority_target(votes | originals),
            }
        )
    return effects


def _fallback_trace(rows):
    """Keep decision-level error categories, never exception text or provider output."""

    def category(value):
        if not value:
            return None
        message = str(value).lower()
        for hint, label in (
            ("missing response fields", "missing_field"),
            ("unknown response fields", "unknown_field"),
            ("illegal action option", "illegal_choice"),
            ("recoverable option_id", "missing_option"),
            ("deadline", "deadline"),
            ("timeout", "timeout"),
            ("connection", "connection"),
            ("rate limit", "rate_limit"),
            ("json", "json_error"),
        ):
            if hint in message:
                return label
        return "other"

    return [
        {
            "day": row.day,
            "phase": str(row.phase),
            "seat": int(row.player_id),
            "initial": category(row.metadata.get("repair_error")),
            "final": category(row.metadata.get("fallback_error")),
        }
        for row in rows
        if row.fallback_used
    ]


def _totals(games):
    keys = (
        "decisions",
        "model_decisions",
        "candidate_decisions",
        "reply_flags",
        "ballot_flags",
        "speech_rewrites",
        "policy_changes",
        "speech_turns",
        "eligible",
        "already_aligned",
        "interventions",
        "adopted",
        "pack_adopted",
        "pack_override_nights",
        "pack_target_changes",
        "info_leak_count",
        "fallback_count",
        "invalid_action_count",
    )
    return {key: sum(game[key] for game in games) for key in keys}


def _match(args, seed, arm):
    from backend.agent_memory import ActorMemoryService
    from backend.application.agents.harness_runtime import build_harness_runtime
    from backend.engine.game import WerewolfGame
    from backend.engine.models import EventType
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.eval.duel import BASELINE
    from backend.eval.duel import CANDIDATE
    from backend.eval.duel import DuelPlanner
    from backend.eval.post_game import build_scoring_inputs
    from backend.eval.provenance import model_decision
    from backend.eval.review import MetricsCalculator
    from backend.eval.speech_signals import speech_signals

    players = build_players(get_role_configuration(args.players), seed=seed)
    for player in players:
        player.id = str(player.seat)
    game = WerewolfGame(seed=seed, players=players, game_id=f"duel-{seed}-{arm}")
    game.pace_phases = False
    game.day_reply_enabled = True
    runtime = build_harness_runtime(players, _config(args), stage_result=lambda *_: None)
    runtime.memory = ActorMemoryService()
    versions = {}
    for player in players:
        version = CANDIDATE if arm in (player.alignment.value, player.role.value) else BASELINE
        versions[player.id] = version
        runtime.profiles[player.id]["strategy_version"] = version
        harness = runtime.harnesses[player.id]
        base = TablePlanner(seed * 100 + player.seat) if args.local_port is None else harness.planner
        harness.planner = DuelPlanner(base, version)
    game.attach_decision_runtime(runtime)
    lineup = [(p.seat, p.role.value, p.name, p.persona, p.model_name) for p in players]
    digest = hashlib.sha256(json.dumps(lineup, sort_keys=True).encode()).hexdigest()
    state = game.play()
    finish = next((event for event in reversed(state.events) if event.type == EventType.GAME_END), None)
    if not state.winner or not finish or finish.payload.get("reason") == "max_days_reached":
        raise RuntimeError("Missing natural end")
    metrics = MetricsCalculator().compute(state)
    rows = state.decision_records
    if not rows or any(
        not (r.metadata["duel"]["version"] == r.metadata.get("strategy_version") == versions[r.player_id]) for r in rows
    ):
        raise RuntimeError("Decision version missing or changed")
    counts = Counter()
    changes = []
    events = {e.id: e for e in state.events}
    for row, execution in zip(rows, build_scoring_inputs(rows, state), strict=True):
        audit = row.metadata["duel"]
        if audit["version"] != CANDIDATE:
            continue
        counts["candidate_decisions"] += 1
        if not audit["recommended"]:
            continue
        counts["eligible"] += 1
        counts["already_aligned"] += audit["original"] == audit["recommended"]
        if audit["intervened"]:
            counts["interventions"] += 1
            seq = _adoption_event(row, audit["recommended"], execution.get("evidence_event_ids", []), events)
            counts["adopted"] += seq is not None
            changes.append(
                {
                    "day": row.day,
                    "phase": row.phase,
                    "seat": row.player_id,
                    **audit,
                    "event_seq": seq,
                    "adopted": seq is not None,
                }
            )

    # The engine asserts visibility on every request. Separately scan delivered
    # public text for Track B risk signals; this is a heuristic, not a proof.
    risks = sum(
        "private_info_leak_risk"
        in speech_signals(e.payload["speech"], e.payload["actor_id"], [], [], day=e.day)["risk_flags"]
        for e in state.events
        if e.type == EventType.CHAT_MESSAGE and e.visibility == "public"
    )
    safety = {
        "info_leak_count": risks,
        "invalid_action_count": sum(not r.is_valid for r in rows),
        "fallback_count": sum(r.fallback_used for r in rows),
    }
    model_count = sum(model_decision(row.provider, row.metadata) for row in rows)
    if args.local_port and not model_count:
        raise RuntimeError("No model-backed actions; check the local server before starting a tournament")
    effects = _pack_effects(game, changes)
    metrics.metadata.update(
        tournament_seed=seed,
        target_role=arm if arm in ("Werewolf", "Seer") else None,
        strategy_version=CANDIDATE if arm != "baseline" else BASELINE,
        decision_count=len(rows),
        llm_decision_count=model_count,
        **safety,
    )
    if args.local_port:
        print(f"seed={seed} arm={arm} decisions={len(rows)} model={model_count}", file=sys.stderr, flush=True)
    return metrics, {
        "seed": seed,
        "lineup": digest,
        "arm": arm,
        "candidate_seats": [p for p, v in versions.items() if v == CANDIDATE],
        "winner": metrics.winner,
        "days": state.day,
        "decisions": len(rows),
        "model_decisions": model_count,
        "reply_flags": sum(bool(r.metadata.get("speech_reply_issue")) for r in rows),
        "ballot_flags": sum(
            bool(r.metadata.get("speech_vote_conflicts") or r.metadata.get("speech_unverified_ballot")) for r in rows
        ),
        "speech_rewrites": sum(
            bool(r.metadata.get("speech_rewritten") or r.metadata.get("speech_repetition_repaired")) for r in rows
        ),
        "policy_changes": sum(bool(r.metadata.get("policy_overridden")) for r in rows),
        "speech_turns": sum(r.parsed_action.get("action_type") == "talk" for r in rows),
        **safety,
        **{
            key: counts[key]
            for key in ("candidate_decisions", "eligible", "already_aligned", "interventions", "adopted")
        },
        "changes": changes,
        "pack_effects": effects,
        "fallback_trace": _fallback_trace(rows),
        "pack_adopted": sum(len(e["originals"]) for e in effects),
        "pack_override_nights": len(effects),
        "pack_target_changes": sum(e["target"] != e["without_overrides"] for e in effects),
    }


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _fingerprint(args):
    """Identify the code, engine setup and model artifact, not the output location."""
    root = Path(__file__).resolve().parents[2]
    files = [Path(__file__).resolve(), *sorted((root / "backend").rglob("*.py"))]
    files.append(root / "configs" / "cognitive_memory.yaml")
    if args.local_port is None:
        domain = root / "backend" / "domains" / "werewolf"
        files.extend((domain / "table_lines.json", domain / "table_roleplay.json"))
    return _digest(
        {
            "sources": {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
            "parameters": {k: v for k, v in vars(args).items() if k not in ("checkpoint", "stage", "pairs")},
            "speech_schema": os.environ.get("DEEPSEEK_SPEECH_JSON_SCHEMA"),
        }
    )


def _score_snapshot(metrics):
    """Only fields needed by TournamentRunner. Omit free text, prompts and private views."""
    fields = (
        "player_id",
        "role",
        "alignment",
        "camp_result_score",
        "role_task_score",
        "vote_score",
        "speech_score",
        "skill_score",
        "survival_score",
        "mistake_penalty",
        "final_score",
        "adjusted_final_score",
    )
    return [
        {
            **{key: getattr(score, key) for key in fields},
            "mistakes": ["[critical]" for m in score.mistakes if str(m).startswith("[critical]")],
        }
        for score in metrics.player_scores
    ]


def _recorded_match(args, seed, arm, fingerprint):
    from backend.eval.types import GameMetrics
    from backend.eval.types import PlayerScore

    if args.checkpoint is None:
        return _match(args, seed, arm)
    folder = args.checkpoint
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{seed}-{arm}.json"
    if path.exists():
        row = json.loads(path.read_text(encoding="utf-8"))
        if row.pop("checksum", None) != _digest(row):
            raise ValueError(f"corrupt checkpoint: {path.name}")
        game = row["game"]
        if row["fingerprint"] != fingerprint or (game["seed"], game["arm"]) != (seed, arm):
            raise ValueError(f"checkpoint belongs to a different experiment: {path.name}")
        scores = [PlayerScore(player_name="", persona_id=None, persona_name=None, **s) for s in row["scores"]]
        return GameMetrics(**row["metrics"], player_scores=scores), game

    metrics, game = _match(args, seed, arm)
    stats = {
        k: getattr(metrics, k)
        for k in (
            "game_id",
            "winner",
            "total_days",
            "total_events",
            "wolf_elimination_rate",
            "village_survival_rate",
            "info_efficiency",
        )
    }
    stats["metadata"] = {
        k: metrics.metadata[k]
        for k in (
            "score_version",
            "tournament_seed",
            "target_role",
            "strategy_version",
            "decision_count",
            "llm_decision_count",
            "info_leak_count",
            "fallback_count",
            "invalid_action_count",
        )
    }
    row = {"fingerprint": fingerprint, "game": game, "metrics": stats, "scores": _score_snapshot(metrics)}
    row["checksum"] = _digest(row)
    with NamedTemporaryFile(mode="w", dir=folder, delete=False, encoding="utf-8") as temp:
        json.dump(row, temp, sort_keys=True)
    Path(temp.name).replace(path)
    return metrics, game


def _run(args):
    from backend.domains.werewolf.autonomy import AUTONOMOUS
    from backend.eval.duel import BASELINE
    from backend.eval.duel import CAMPS
    from backend.eval.duel import CANDIDATE
    from backend.eval.duel import direct_summary
    from backend.eval.duel import verdict
    from backend.eval.evolution import TournamentRunner

    report = {
        "decision_policy": "table-bot" if args.local_port is None else AUTONOMOUS,
        "schema_version": 3,
        "pack_target_change_unit": "night, all executed wolf overrides reverted with other ballots fixed",
        "simulated": args.local_port is None,
        "model": _config(args)["model"],
        "players": args.players,
        "baseline": BASELINE,
        "candidate": CANDIDATE,
        "adoption_unit": "policy change accepted by engine, not model agreement",
        "info_leak_count_scope": "Track B public speech risk flags",
    }
    fingerprint = _fingerprint(args)
    report["fingerprint"] = fingerprint
    report["model_revision"] = args.model_revision
    games = []
    direct, status = None, None
    runner = TournamentRunner()
    direct_seeds = range(args.seed, args.seed + args.pairs) if args.stage in {"all", "direct"} else []
    seeds = runner.validate_seeds(range(args.seed + 10, args.seed + 30)) if args.stage in {"all", "regression"} else []
    report["held_out_lineups"] = runner.validate_lineups([*direct_seeds, *seeds], players=args.players)
    if direct_seeds:
        for i, seed in enumerate(direct_seeds):
            for camp in CAMPS if i % 2 == 0 else reversed(CAMPS):
                _, game = _recorded_match(args, seed, camp, fingerprint)
                games.append({**game, "candidate_camp": camp})
        direct = direct_summary(games)
        report["direct"] = {"summary": direct, "totals": _totals(games), "games": list(games)}
    if seeds:
        # 同一副牌先后只改变一个角色。两份报告共享基线，不能重复累计这 20 场。
        roles = {"regression": "Werewolf", "seer_regression": "Seer"}
        arms = ["baseline", *roles.values()]
        by_arm = {arm: [] for arm in arms}
        held_out = []
        for i, seed in enumerate(seeds):
            trio = []
            offset = i % len(arms)
            for arm in arms[offset:] + arms[:offset]:
                metrics, game = _recorded_match(args, seed, arm, fingerprint)
                by_arm[arm].append(metrics)
                trio.append(game)
            if len({g["lineup"] for g in trio}) != 1:
                raise RuntimeError("Paired regression lineup changed")
            held_out.extend(trio)
        games.extend(held_out)
        statuses = []
        for key, role in roles.items():
            paired_games = [g for g in held_out if g["arm"] in ("baseline", role)]
            comparison = runner.compare_paired_seed_results(by_arm["baseline"], by_arm[role], target_role=role)
            decision = runner.acceptance_policy.decide(evolution_comparison=comparison)
            statuses.append(decision.status)
            alignment = "wolf" if role == "Werewolf" else "village"
            report[key] = {
                "role": role,
                "totals": _totals(paired_games),
                "wins": {arm: sum(m.winner == alignment for m in by_arm[arm]) for arm in ("baseline", role)},
                "comparison": comparison.to_dict(),
                "policy_diagnostic_only": decision.to_dict(),
                "games": paired_games,
            }
        status = next(s for s in ("rolled_back", "needs_more_trials", "promoted") if s in statuses)
    unsafe = any(
        g["info_leak_count"]
        or g["invalid_action_count"]
        or g["fallback_count"]
        or g["interventions"] != g["adopted"]
        or not report["simulated"]
        and g["model_decisions"] != g["decisions"]
        for g in games
    )
    report["totals"] = _totals(games)
    # 两种干预在直接换边和各自的独立回归中都要有实际执行记录。
    adopted_by_arm = {arm: sum(g["adopted"] for g in games if g["arm"] == arm) for arm in (*CAMPS, "Werewolf", "Seer")}
    report["adopted_by_arm"] = adopted_by_arm
    adopted = min(adopted_by_arm.values())
    report["status"] = verdict(direct, status, simulated=report["simulated"], adopted=adopted, unsafe=unsafe)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", "direct", "regression"), default="all")
    parser.add_argument("--players", choices=range(7, 13), type=int, default=7)
    parser.add_argument("--seed", type=int, default=101)
    parser.add_argument("--pairs", type=int, choices=range(1, 11), default=10, help="direct pairs; <10 is a smoke test")
    parser.add_argument("--local-port", type=int)
    parser.add_argument("--model")
    parser.add_argument("--context-tokens", type=int, default=6000)
    parser.add_argument(
        "--checkpoint", type=Path, help="Save each finished game in this local directory and resume matching inputs"
    )
    parser.add_argument("--model-revision", help="Fixed model artifact identifier, e.g. SHA-256 of the local weights")
    args = parser.parse_args(argv)
    if args.checkpoint and args.local_port and not (args.model_revision or "").strip():
        parser.error("model checkpoints require --model-revision")
    if (
        (args.local_port is None) != (not args.model)
        or args.local_port is not None
        and not 0 < args.local_port <= 65535
    ):
        parser.error("set --local-port 1..65535 and --model together")
    if "backend.db.database" in sys.modules:
        parser.error("start this experiment in a fresh Python process")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory(prefix="werewolf-duel-") as folder:
        os.environ.update(
            AIWEREWOLF_SKIP_DOTENV="true",
            DATABASE_URL="",
            AIWEREWOLF_DB_URL="",
            AIWEREWOLF_SQLITE_PATH=str(Path(folder) / "unused.db"),
            REQUIRE_DB="false",
            SERVICE_EVENT_LOG="",
            _TEST_ALLOW_FAKE_LLM="true" if args.local_port is None else "false",
            NO_PROXY="127.0.0.1",
            no_proxy="127.0.0.1",
        )
        report = _run(args)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
