"""Freeze eligible advice from read-only histories, then play both camps against the unchanged planner.

No action is forced by this experiment. Prompt delivery cannot establish adoption.
The direct test never deploys a candidate, even if its observed win rate is high.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from scripts.experiments import track_b_model_pair as paired
from scripts.experiments import track_c_duel as duel

VERSION = "advice-v2"


def _model_row(row, model):
    from backend.eval.provenance import model_decision

    return model_decision(row.provider, row.metadata) and row.model_name == model and not row.fallback_used


def _empty_seer_votes():
    return {
        group: Counter(opportunities=0, hit=0, miss=0, overridden=0, repaired=0, no_target=0, unverified=0)
        for group in ("baseline", "prompted", "trimmed", "not_offered")
    }


def _seer_vote_outcome(row, scored, events):
    """Match the committed ballot to the actor's own checks and legal choices at decision time."""
    from backend.eval.advice_alignment import prior_checks

    reason = scored.get("learning_block_reason")
    if reason and reason != "policy_overridden":
        return "unverified"
    vote = events[scored["evidence_event_ids"][0]]
    view = scored["observation"]
    # The engine projects only living targets and, for a runoff, only tied candidates.
    legal = {p["id"] for p in view.get("legal_targets", ()) if p.get("alive") is True}
    if vote.payload.get("badge_election") or vote.payload.get("agent_fallback") or scored["target_id"] not in legal:
        return "unverified"
    checks = prior_checks(row, view, events.values(), vote.seq)
    if checks is None:
        return "unverified"
    wolves = legal.intersection(item.get("target_id") for item in checks if item["is_wolf"])
    if not wolves:
        return "no_target"
    if reason == "policy_overridden" or row.metadata.get("policy_overridden"):
        return "overridden"
    if row.metadata.get("repair_used") or row.metadata.get("syntax_recovered"):
        return "repaired"
    return "hit" if scored["target_id"] in wolves else "miss"


def _seer_votes(state, model):
    """Descriptive agreement only. Never infer adoption or read another player's alignment."""
    from backend.engine.models import Role
    from backend.eval.duel import BASELINE
    from backend.eval.post_game import build_scoring_inputs

    seers = {p.id for p in state.players if p.role == Role.SEER}
    rows = [r for r in state.decision_records if r.phase == "DAY_VOTE" and r.request == "VOTE" and r.player_id in seers]
    events = {e.id: e for e in state.events}
    counts = _empty_seer_votes()
    # Match before filtering so an excluded first vote cannot be reused as a runoff.
    for row, scored in zip(rows, build_scoring_inputs(rows, state), strict=True):
        if not _model_row(row, model):
            continue
        meta = row.metadata
        if meta["strategy_version"] == BASELINE:
            group = "baseline"
        elif (meta.get("context_budget") or {}).get("cross_episode_tips_in_prompt"):
            group = "prompted"
        else:
            group = "trimmed" if meta.get("cross_episode_tips") else "not_offered"
        outcome = _seer_vote_outcome(row, scored, events)
        counts[group][outcome] += 1
        counts[group]["opportunities"] += outcome in {"hit", "miss", "overridden", "repaired"}
    return counts


def vote_future_summary(cases, camp):
    """The first local branch keeps the prompted vote. The second substitutes its stable control."""
    totals = Counter(
        cases=len(cases),
        runs=0,
        changed_exile=0,
        later_attack_changes=0,
        favored_advice=0,
        favored_control=0,
        same_winner=0,
        stable_favored_advice=0,
        stable_favored_control=0,
        reaction_tested=0,
        reaction_sensitive=0,
    )
    other = "wolf" if camp == "village" else "village"
    for case in cases:
        for key in ("runs", "changed_exile", "later_attack_changes"):
            totals[key] += case[key]
        favored = case[f"{camp}_to_{other}"]
        opposed = case[f"{other}_to_{camp}"]
        totals.update(
            favored_advice=favored,
            favored_control=opposed,
            same_winner=case["runs"] - favored - opposed,
            stable_favored_advice=favored == case["runs"],
            stable_favored_control=opposed == case["runs"],
            reaction_tested=bool(case.get("reaction_study", {}).get("tested")),
            reaction_sensitive=bool(case.get("reaction_study", {}).get("sensitive")),
        )
    return totals


def _game(args, seed, camp, tips, paused=(), pacer=None):
    from backend.agent_memory import ActorMemoryService
    from backend.application.agents.harness_runtime import build_harness_runtime
    from backend.engine.models import EventType
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.eval.advice_alignment import advice_alignment
    from backend.eval.advice_promotion import role_scores
    from backend.eval.duel import BASELINE
    from backend.eval.speech_signals import speech_signals
    from backend.eval.village_exchange import village_exchange
    from scripts.experiments.ballot_futures import BallotStudy

    players = build_players(get_role_configuration(args.players), seed=seed)
    for p in players:
        p.id = str(p.seat)
    game = BallotStudy(seed=seed, players=players, game_id=f"learned-{seed}-{camp}")
    game.pace_phases = False
    game.day_reply_enabled = True
    lineup = duel._digest([(p.seat, p.role.value, p.name, p.persona) for p in players])
    config = paired.model_config(args)
    runtime = build_harness_runtime(players, config, stage_result=lambda *_: None)
    runtime.memory = ActorMemoryService()
    candidates = {p.id: p.role.value for p in players if p.alignment.value == camp}
    for p in players:
        profile = runtime.profiles[p.id]
        profile["strategy_version"] = VERSION if p.id in candidates else BASELINE
        profile["strategy_bias"] = tips.get(p.role.value, {}) if p.id in candidates else {}
        if config["provider"] == "fake":
            runtime.harnesses[p.id].planner = duel.TablePlanner(seed * 100 + p.seat)
    shadow_limit = getattr(args, "shadow_decisions", 0)
    if shadow_limit:
        from backend.eval.advice_shadow import record_candidates
        from backend.eval.advice_shadow import shadow_game

        wrap = partial(paired.CloudCalls, pacer=pacer) if config["provider"] == "siliconflow" else lambda client: client
        recorders = record_candidates(runtime, candidates, wrap)
        for actor, recorder in recorders.items():
            recorder.paused = {rule["scene"] for rule in paused if rule["role"] == candidates[actor]}
    observers = paired.observe_cloud(runtime, config, (p.id for p in players), pacer)
    game.attach_decision_runtime(runtime)
    state = game.play()
    end = next((e for e in reversed(state.events) if e.type == EventType.GAME_END), None)
    if not state.winner or not end or end.payload.get("reason") == "max_days_reached":
        raise RuntimeError("Missing natural end")
    rows = state.decision_records
    by_phase = Counter()
    counts = Counter()
    for row in rows:
        meta = row.metadata
        role = candidates.get(row.player_id)
        expected = len(tips.get(role, {}).get(row.phase, []))
        offered = meta.get("cross_episode_tips", 0)
        delivered = (meta.get("context_budget") or {}).get("cross_episode_tips_in_prompt", 0)
        if (
            meta.get("strategy_version") != (VERSION if role else BASELINE)
            or offered != expected
            or not 0 <= delivered <= offered
        ):
            raise RuntimeError("Advice scope or version mismatch")
        real = _model_row(row, config["model"])
        counts["model_decisions"] += real
        counts["candidate_decisions"] += bool(role)
        counts["tips_requested"] += offered
        counts["baseline_tips"] += 0 if role else delivered
        if real and delivered:
            by_phase[row.phase] += 1
            counts["tips_in_prompt"] += delivered
    if not 0 < counts["candidate_decisions"] < len(rows):
        raise RuntimeError("Missing decisions for one side")
    if config["provider"] != "fake" and not counts["model_decisions"]:
        raise RuntimeError("Missing model decisions")
    shadow = None
    if shadow_limit:
        cases = []
        unverified = 0

        def on_vote(row, vote, without_target):
            nonlocal unverified
            pk = bool(vote.payload.get("is_pk_vote"))
            # Score target direction only after play has ended. A better target does not imply a win.
            hit = state.player(vote.payload["target_id"]).alignment.value != camp
            control = state.player(without_target).alignment.value != camp
            direction = "target_same" if hit == control else "target_gain" if hit else "target_loss"
            try:
                case = game.compare(vote.day, pk, row.player_id, without_target)
            except (KeyError, ValueError, RuntimeError):
                # A missing point or censored local continuation must not cost another real game.
                unverified += 1
                return {direction: 1, "unverified": 1}
            cases.append(case)
            return {direction: 1, **vote_future_summary([case], camp)}

        shadow = shadow_game(state, recorders, config["model"], tips, shadow_limit, seed, on_vote=on_vote)
        shadow["vote_futures"] = dict(vote_future_summary(cases, camp), unverified=unverified)
        shadow["cloud_calls"] = (
            paired.cloud_totals(r.replay_client.report() for r in recorders.values())
            if config["provider"] == "siliconflow"
            else None
        )
    return {
        "seed": seed,
        "camp": camp,
        "candidate_camp": camp,
        "winner": state.winner.value,
        "ending": end.payload["reason"],
        "days": end.day,
        "village_exchange": village_exchange(state),
        "village_votes": paired.village_votes(state),
        "ballot_futures": game.futures(),
        "exits": paired.exit_counts(state),
        "lineup": lineup,
        **role_scores(state),
        "cloud_calls": paired.cloud_game_report(observers, rows),
        "decisions": len(rows),
        "model_decisions": counts["model_decisions"],
        "candidate_decisions": counts["candidate_decisions"],
        "tips_requested": counts["tips_requested"],
        "tips_in_prompt": counts["tips_in_prompt"],
        "baseline_tips": counts["baseline_tips"],
        "prompted_decisions_by_phase": dict(by_phase),
        "seer_votes": _seer_votes(state, config["model"]),
        "advice_alignment": advice_alignment(state, config["model"], tips),
        "advice_shadow": shadow,
        "vote_preview": paired.vote_preview_counts(rows),
        "invalid_action_count": sum(not r.is_valid for r in rows),
        "fallback_count": sum(r.fallback_used for r in rows),
        "policy_changes": sum(bool(r.metadata.get("policy_overridden")) for r in rows),
        "speech_rewrites": sum(
            bool(r.metadata.get("speech_rewritten") or r.metadata.get("speech_repetition_repaired")) for r in rows
        ),
        "info_leak_count": sum(
            "private_info_leak_risk"
            in speech_signals(e.payload["speech"], e.payload["actor_id"], [], [], day=e.day)["risk_flags"]
            for e in state.events
            if e.type == EventType.CHAT_MESSAGE and e.visibility == "public"
        ),
    }


def balance_summary(games):
    """One terminal outcome per game. An advice win does not identify the winning camp."""
    winners = {}
    forecasts = [case for g in games for case in g["ballot_futures"]["cases"]]
    for game in games:
        winners.setdefault(game["seed"], set()).add(game["winner"])
    return {
        "endings": dict(Counter(g["ending"] for g in games)),
        "exits": paired.sum_exits(games),
        "local_futures": {
            "cases": len(forecasts),
            "two_nights_or_more": sum(c["days_forward"] >= 2 for c in forecasts),
            **{
                key: sum(c[key] for c in forecasts)
                for key in (
                    "runs",
                    "changed_exile",
                    "later_attack_changes",
                    "later_exile_changes",
                    "stable_pair",
                    "unanimous_reversal",
                    "village_to_wolf",
                    "wolf_to_village",
                )
            },
        },
        "village_exchange": {
            key: sum(g["village_exchange"][key] for g in games) for key in games[0]["village_exchange"]
        }
        if games
        else {},
        "wolf_wins": sum(g["winner"] == "wolf" for g in games),
        "village_wins": sum(g["winner"] == "village" for g in games),
        "days": sum(g["days"] for g in games),
        "same_winner_pairs": sum(len(camps) == 1 for camps in winners.values()),
        "by_advice_camp": {
            camp: paired.summarize_village_votes({g["seed"]: g["village_votes"] for g in games if g["camp"] == camp})
            for camp in ("wolf", "village")
        },
    }


def _screen(folder, header, tips):
    """Read original game checkpoints only. No paths, advice text or other experiment state enters a prompt."""
    from backend.eval.advice_context import vote_screen
    from backend.eval.advice_promotion import held_out_fingerprint
    from backend.eval.evolution import TournamentRunner
    from scripts.experiments.track_c_review import _load

    source, games = _load(folder)
    old, new = source["conditions"], header["conditions"]

    def common(meta):
        return {k: v for k, v in meta.items() if k not in ("seed", "pairs")}

    def sources(meta):
        return {k: v for k, v in meta["sources"].items() if k not in ("held_out_lineups", "held_out_fingerprint")}

    if (
        header["simulated"]
        or not new["shadow_decisions"]
        or source.get("screening")
        or common(old) != common(new)
        or sources(source) != sources(header)
        or source["candidate"] != header["candidate"]
        or len(games) != 2 * old["pairs"]
    ):
        raise ValueError("Missing or incompatible screening evidence")
    seeds = range(new["seed"], new["seed"] + new["pairs"])
    TournamentRunner.validate_lineups([*range(old["seed"], old["seed"] + old["pairs"]), *seeds], players=new["players"])
    stats = header["sources"]

    def held_out():
        return held_out_fingerprint(stats["source_fingerprint"], header["candidate"], new["players"], seeds)

    if stats.get("held_out_fingerprint") != held_out():
        raise ValueError("Unverified held-out schedule")
    result = vote_screen((source, games))
    if not result["verified_pairs"]:
        raise ValueError("No verified screening pairs")
    paused = result["paused"]
    if paused:
        header["candidate"] = f"{VERSION}-{duel._digest([tips, paused])}"
        header["sources"] = dict(stats, held_out_fingerprint=held_out())
    header["screening"] = {"evidence": duel._digest([source, games]), "paused": paused}
    return paused


def run(args, tips, stats):
    from backend.domains.werewolf.lessons import allowed_advice
    from backend.eval.advice_alignment import summarize_alignment
    from backend.eval.advice_promotion import assess
    from backend.eval.duel import BASELINE

    lessons = [(role, phase, values) for role, phases in tips.items() for phase, values in phases.items()]
    if (
        not lessons
        or stats["source_games"] < 2
        or any(
            not 1 <= len(values) <= 2 or not all(allowed_advice(phase, role, tip) for tip in values)
            for role, phase, values in lessons
        )
    ):
        raise ValueError("Missing eligible independent sources or invalid candidate")
    config = paired.model_config(args)
    simulated = config["provider"] == "fake"
    shadow_limit = getattr(args, "shadow_decisions", 0)
    if type(shadow_limit) is not int or not 0 <= shadow_limit <= 100 or (simulated and shadow_limit):
        raise ValueError("Use --shadow-decisions 1..100 with an explicit model")
    pacer = paired.cloud_pacer(args)
    conditions = {
        **({"cloud_tpm": pacer.tpm} if pacer else {}),
        "shadow_decisions": shadow_limit,
        "players": args.players,
        "seed": args.seed,
        "pairs": args.pairs,
        "context_tokens": args.context_tokens,
        "model": config["model"],
        "provider": config["provider"],
        "revision": args.model_revision,
        "fingerprint": duel._digest(
            [
                duel._fingerprint(SimpleNamespace(local_port=None)),
                *[
                    hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in (
                        Path(__file__),
                        Path(paired.__file__),
                        Path(__file__).with_name("learned_snapshot.py"),
                        Path(__file__).with_name("ballot_futures.py"),
                    )
                ],
            ]
        ),
    }
    header = {
        "conditions": conditions,
        "sources": stats,
        "simulated": simulated,
        "baseline": BASELINE,
        "candidate": f"{VERSION}-{duel._digest(tips)}",
        "lessons": sum(len(values) for _, _, values in lessons),
    }
    paused = _screen(args.screen_from, header, tips) if getattr(args, "screen_from", None) else ()
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = args.output / "manifest.json"
    if manifest.exists():
        if paired._read(manifest) != header:
            raise ValueError("Output belongs to a different candidate or experiment")
    else:
        paired._write(manifest, header)
    games = []
    run_id = duel._digest(header)
    for seed, camp in paired._schedule(conditions):
        path = args.output / f"{seed}-{camp}.json"
        if path.exists():
            game = paired._resume(path, run_id, seed, camp)
        else:
            game = _game(args, seed, camp, tips, paused, pacer)
            paired._write(path, {"run": run_id, "game": game})
            print(
                f"seed={seed} camp={camp} model={game['model_decisions']} tips={game['tips_in_prompt']}",
                file=sys.stderr,
                flush=True,
            )
        games.append(game)
    totals = {
        key: sum(g[key] for g in games)
        for key in (
            "decisions",
            "model_decisions",
            "candidate_decisions",
            "tips_requested",
            "tips_in_prompt",
            "baseline_tips",
            "invalid_action_count",
            "fallback_count",
            "info_leak_count",
            "speech_rewrites",
            "policy_changes",
        )
    }
    calls = paired.cloud_totals(g["cloud_calls"] for g in games if g.get("cloud_calls"))
    shadow = None
    if shadow_limit:
        from backend.eval.advice_shadow import summarize_shadows

        reports = [game["advice_shadow"] for game in games]
        shadow = summarize_shadows(reports)
        shadow["vote_futures"] = {
            key: sum(r["vote_futures"][key] for r in reports) for key in reports[0]["vote_futures"]
        }
        shadow["cloud_calls"] = paired.cloud_totals(r["cloud_calls"] for r in reports if r.get("cloud_calls"))
    review = assess((header, games))
    if shadow_limit:
        from backend.eval.advice_context import vote_screen

        review["vote_screen"] = vote_screen((header, games))
    seer_votes = _empty_seer_votes()
    for game in games:
        for group, counts in game["seer_votes"].items():
            seer_votes[group].update(counts)
    return {
        **header,
        "totals": totals,
        "cloud_calls": calls,
        "summary": review["trial"]["summary"],
        "balance": balance_summary(games),
        "seer_votes": seer_votes,
        "advice_alignment": summarize_alignment(games),
        "advice_shadow": shadow,
        "vote_preview": {key: sum(g["vote_preview"][key] for g in games) for key in paired.vote_preview_counts([])},
        **review,
        "games": games,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("histories", type=Path, nargs="+")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--players", type=int, choices=range(7, 13), default=9)
    parser.add_argument("--seed", type=int, default=1301)
    parser.add_argument("--pairs", type=int, choices=range(1, 11), default=10)
    parser.add_argument(
        "--shadow-decisions",
        type=int,
        default=0,
        choices=range(101),
        metavar="N",
        help="After each game replay up to N eligible decisions with advice and twice without (0..100, default off).",
    )
    parser.add_argument(
        "--screen-from",
        type=Path,
        help="Pause adverse role-specific vote advice in matching situations using a separate prior trial.",
    )
    paired.add_model_arguments(parser)
    args = parser.parse_args(argv)
    if args.screen_from and not args.shadow_decisions:
        parser.error("--screen-from requires --shadow-decisions")
    if args.shadow_decisions and not (args.siliconflow or args.local_port):
        parser.error("--shadow-decisions requires --local-port or --siliconflow")
    with paired.isolated_experiment(parser, args):
        from backend.eval.advice_promotion import held_out_fingerprint
        from scripts.experiments.learned_snapshot import build_snapshot

        seeds = range(args.seed, args.seed + args.pairs)
        tips, stats = build_snapshot(args.histories, args.players, evaluation_seeds=seeds)
        stats["held_out_fingerprint"] = held_out_fingerprint(
            stats["source_fingerprint"], f"{VERSION}-{duel._digest(tips)}", args.players, seeds
        )
        report = run(args, tips, stats)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
