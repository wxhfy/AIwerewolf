"""Track B paired model benchmark against the same table-bot-v6 opponents.

Run "play --output A --seed 901 --pairs 1 --local-port PORT --model NAME
--model-revision SHA" separately for each local model, changing the directory and
revision. Omit all model options on both runs for an offline rehearsal. Then run
"compare --a A --b B" to write a JSON report to stdout without loading a model.
One seed costs two games per model. This does not promote or train any agent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from collections import Counter
from collections import defaultdict
from contextlib import contextmanager
from math import log
from math import sqrt
from pathlib import Path
from statistics import fmean
from tempfile import NamedTemporaryFile
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from time import sleep
from types import SimpleNamespace

from scripts.experiments import track_c_duel as duel

CAMPS = ("wolf", "village")
METRICS = ("final", "process", "role_task", "speech", "vote", "skill")
BOT = "table-bot-v6"


CLOUD_MODELS = ("Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-R1-0528-Qwen3-8B", "THUDM/GLM-4-9B-0414")


class CloudPacer:
    """One per experiment. Meter observed tokens across seats, repairs and shadow calls."""

    def __init__(self, tpm):
        self.tpm = tpm
        self.ready = 0.0
        self.lock = Lock()

    def complete(self, client, messages, **params):
        timeout = params.get("request_timeout_seconds")
        queued = monotonic()
        with self.lock:
            wait = max(0.0, self.ready - monotonic())
            if timeout is not None and monotonic() - queued + wait >= timeout:
                raise TimeoutError("Model token budget would exceed the decision deadline")
            if wait:
                sleep(wait)
            start = monotonic()
            if timeout is not None:
                remaining = timeout - (start - queued)
                if remaining <= 0:
                    raise TimeoutError("Model token budget exhausted the decision deadline")
                params["request_timeout_seconds"] = remaining
            # Missing usage or a failed call still consumes a slot. Leave room for provider-side
            # accounting differences and do not treat failed calls as free retries.
            self.ready = start + 60 * 4096 / self.tpm
            result = client.complete(messages, **params)
            usage = result.get("usage") if isinstance(result, dict) else None
            tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(tokens) is int and tokens > 0:
                self.ready = start + 60 * tokens / self.tpm
            return result


def cloud_pacer(args):
    tpm = getattr(args, "cloud_tpm", None)
    if tpm is None:
        return None
    if not getattr(args, "siliconflow", False) or type(tpm) is not int or tpm <= 0:
        raise ValueError("Use a positive --cloud-tpm with --siliconflow only")
    return CloudPacer(tpm)


class CloudCalls:
    """One observer per seat, including all correction calls. Store only counts and error categories."""

    def __init__(self, client, pacer=None):
        self.pacer = pacer
        self.client = client
        self.counts = Counter(
            requests=0, completed=0, unconfirmed=0, reported_retries=0, truncated=0, usage_records=0, tokens=0
        )
        self.errors = Counter()
        self.completions = []

    def record_completion(self, request_id, phase, kind, stage, truncated):
        self.completions.append((request_id, phase, kind, stage, truncated))

    def __getattr__(self, name):
        return getattr(self.client, name)

    def complete(self, messages, **params):
        from backend.agent_harness.model import classify_model_error
        from backend.agent_harness.response import response_truncated

        self.counts["requests"] += 1
        try:
            if self.pacer:
                result = self.pacer.complete(self.client, messages, **params)
            else:
                result = self.client.complete(messages, **params)
        except Exception as error:
            self.errors[classify_model_error(error)] += 1
            raise
        if not isinstance(result, dict) or result.get("model") != self.client.model:
            self.counts["unconfirmed"] += 1
            raise RuntimeError("Cloud model unconfirmed")
        self.counts["completed"] += 1
        retries = result.get("_retry_count")
        if type(retries) is int and retries > 0:
            self.counts["reported_retries"] += retries
        self.counts["truncated"] += response_truncated(result)
        usage = result.get("usage")
        tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(tokens) is int and tokens >= 0:
            self.counts["usage_records"] += 1
            self.counts["tokens"] += tokens
        return result

    def report(self):
        return {**self.counts, "errors": dict(self.errors)}


def observe_cloud(runtime, config, subjects, pacer=None):
    if config["provider"] != "siliconflow":
        return []
    observers = []
    for player_id in subjects:
        planner = runtime.harnesses[player_id].planner
        planner.client = CloudCalls(planner.client, pacer)
        planner.on_completion = planner.client.record_completion
        observers.append(planner.client)
    return observers


def _resolution(row):
    if not row:
        return "unrecorded"
    if row.fallback_used:
        return "fallback"
    if not row.is_valid:
        return "invalid"
    for flag in (
        "policy_overridden",
        "speech_rewritten",
        "speech_repetition_repaired",
        "repair_used",
        "syntax_recovered",
    ):
        if row.metadata.get(flag):
            return flag
    return "accepted"


def _stage_rows(stages):
    return [
        {"phase": phase, "kind": kind, "stage": stage, **counts}
        for (phase, kind, stage), counts in sorted(stages.items())
    ]


def cloud_game_report(observers, rows):
    """Join in memory only. Two witch actions can share one request, and one request can have several calls."""
    calls = cloud_totals(c.report() for c in observers)
    if not calls:
        return None
    decisions = {r.metadata.get("harness_request_id"): r for r in rows}
    initial, affected = set(), set()
    stages = defaultdict(Counter)
    for observer in observers:
        for request_id, phase, kind, stage, truncated in observer.completions:
            key = phase, kind, stage
            if stage == "initial":
                initial.add(request_id)
            stages[key]["completed"] += 1
            stages[key]["truncated"] += truncated
            if truncated and (key, request_id) not in affected:
                affected.add((key, request_id))
                stages[key][_resolution(decisions.get(request_id))] += 1
    calls["decision_requests"] = len(decisions)
    calls["missing_receipts"] = len(decisions.keys() - initial)
    calls["unattributed_completed"] = calls["completed"] - sum(s["completed"] for s in stages.values())
    calls["unmatched_receipts"] = len(initial - decisions.keys())
    calls["affected_decisions"] = len({rid for _, rid in affected})
    calls["by_stage"] = _stage_rows(stages)
    return calls


def cloud_unverified(calls, actions):
    if not calls:
        return False
    if "missing_receipts" not in calls:
        return bool(calls["unconfirmed"] or calls["completed"] < actions)
    return any(
        calls.get(key) for key in ("unconfirmed", "missing_receipts", "unmatched_receipts", "unattributed_completed")
    )


def cloud_totals(reports):
    counts, errors = Counter(), Counter()
    stages = defaultdict(Counter)
    detailed = False
    for report in reports:
        errors.update(report["errors"])
        counts.update({k: v for k, v in report.items() if k not in {"errors", "by_stage"}})
        detailed |= "by_stage" in report
        for row in report.get("by_stage", ()):
            key = row["phase"], row["kind"], row["stage"]
            stages[key].update({k: v for k, v in row.items() if k not in {"phase", "kind", "stage"}})
    if not counts:
        return None
    result = {**counts, "errors": dict(errors)}
    if detailed:
        result["by_stage"] = _stage_rows(stages)
        result["unattributed_completed"] = counts["completed"] - sum(s["completed"] for s in stages.values())
    return result


def model_config(args):
    """Require an explicit provider. Never put the server credential into experiment state."""
    if not getattr(args, "siliconflow", False):
        return duel._config(args)
    if args.model not in CLOUD_MODELS or args.local_port is not None or not (args.model_revision or "").strip():
        raise ValueError("Select a supported SiliconFlow model and revision without --local-port")
    if not os.getenv("SILICONFLOW_API_KEY", "").strip():
        raise ValueError("SILICONFLOW_API_KEY is required for --siliconflow")
    return {
        "provider": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": args.model,
        "model_pool": [],
        "temperature": 0,
        "tool_calling": False,
        "harness_mode": "direct",
        "max_retries": 1,
        "timeout": 90,
        "deadline_ms": 180_000,
        "context_input_tokens": args.context_tokens,
    }


def vote_preview_counts(rows):
    """只记送达和动作来源。提示入模无法证明它改变了投票。"""
    counts = Counter(votes=0, included=0, pruned=0, unavailable=0, unrecorded=0, included_unassisted=0)
    for row in rows:
        if row.phase != "DAY_VOTE" or row.request != "VOTE":
            continue
        counts["votes"] += 1
        status = (row.metadata.get("context_budget") or {}).get("vote_preview")
        counts[status if status in ("included", "pruned", "unavailable") else "unrecorded"] += 1
        if status == "included" and _resolution(row) == "accepted" and not row.metadata.get("simulated"):
            counts["included_unassisted"] += 1
    return dict(counts)


def exit_counts(state):
    """Postgame only. Count each confirmed death once, regardless of declarations or pending actions."""
    from backend.engine.models import EventType

    if not state.winner:
        return None
    deaths = {p.id: p for p in state.players if not p.alive}
    totals = Counter()
    for event in state.events:
        if event.type != EventType.PLAYER_DIED:
            continue
        player = deaths.pop(event.payload.get("player_id"), None)
        reason = event.payload.get("reason")
        if (
            not player
            or player.death_day != event.day
            or player.death_reason != reason
            or reason not in {"vote", "wolf", "poison", "hunter", "milk_through", "boom"}
        ):
            return None
        camp = player.alignment.value
        cause = "attack" if reason == "wolf" else reason
        totals[f"{cause}_{camp}"] += 1
        if event.day == 1 and reason in {"wolf", "milk_through", "poison"}:
            totals[f"first_night_{camp}"] += 1
    return None if deaths else dict(totals)


def sum_exits(games):
    if not games or any(g.get("exits") is None for g in games):
        return None
    total = Counter()
    for game in games:
        total.update(game["exits"])
    return dict(total)


def village_votes(state):
    """Post-game only. Compare legal single-ballot changes against verified final rounds."""
    from backend.engine.models import Alignment
    from backend.engine.voting import top_targets
    from backend.eval.game_replay import extract_vote_snapshot
    from backend.eval.game_replay import recompute_vote_flip
    from backend.eval.game_replay import resolve_vote
    from backend.eval.review import _exile_ballot

    roles = {p.id: p.role.value for p in state.players}
    seats = {p.id: p.seat for p in state.players}
    wolves = {p.id for p in state.players if p.alignment == Alignment.WOLF}
    rounds, unverified = [], []
    for day in sorted({e.day for e in state.events if _exile_ballot(e)}):
        snap = extract_vote_snapshot(state.events, day, roles=roles)
        if not snap or resolve_vote(snap) != snap.actual_exile:
            unverified.append(day)
            continue
        tally = snap.tally(dict(snap.votes))
        if not snap.pk_targets and len(top_targets(tally)) > 1:
            # The game can be interrupted during PK speeches. No decisive ballot then.
            unverified.append(day)
            continue
        votes = [(v, t) for v, t in snap.votes if v not in wolves]
        hits = [seats[t] for _, t in votes if t in wolves]
        candidates = wolves.intersection(snap.pk_targets or snap.eligible_targets)
        flips = []
        if snap.actual_exile not in wolves:
            for voter, old in votes:
                for new in sorted(candidates - {old}, key=seats.get):
                    if recompute_vote_flip(snap, voter, new)["new_exile"] == new:
                        flips.append({"voter": seats[voter], "from": seats[old], "to": seats[new]})
        rounds.append(
            {
                "day": day,
                "pk": bool(snap.pk_targets),
                "tally": [{"seat": seats[t], "weight": tally[t]} for t in sorted(tally, key=seats.get)],
                "wolf_candidate": bool(candidates),
                "ballots": len(votes),
                "hits": len(hits),
                "wolf_targets": sorted(set(hits)),
                "exile": seats.get(snap.actual_exile),
                "wolf_exiled": snap.actual_exile in wolves,
                "flips": flips,
            }
        )
    return {"rounds": rounds, "unverified_days": unverified}


def _village_summary(index, eligible):
    reports = {seed: index[seed, "village"].get("village_votes") for seed in eligible}
    return summarize_village_votes(reports)


def summarize_village_votes(reports):
    """Aggregate completed rounds only, retaining missing or unverified observations."""
    recorded = [r for r in reports.values() if r is not None]
    rows = [row for report in recorded for row in report["rounds"]]
    return {
        "games": len(recorded),
        "missing_seeds": [seed for seed, report in reports.items() if report is None],
        "unverified_days": sum(len(report["unverified_days"]) for report in recorded),
        "rounds": len(rows),
        "ballots": sum(r["ballots"] for r in rows),
        "hits": sum(r["hits"] for r in rows),
        "no_wolf_candidate_rounds": sum(not r["wolf_candidate"] for r in rows),
        "no_hit_rounds": sum(r["wolf_candidate"] and r["ballots"] > 0 and not r["hits"] for r in rows),
        "split_wolf_rounds": sum(len(r["wolf_targets"]) > 1 for r in rows),
        "wolf_exiles": sum(r["wolf_exiled"] for r in rows),
        "one_vote_rounds": sum(bool(r["flips"]) for r in rows),
        "consolidation_rounds": sum(
            any(f["from"] in r["wolf_targets"] and f["to"] in r["wolf_targets"] for f in r["flips"]) for r in rows
        ),
    }


def _game(args, seed, camp, pacer=None):
    from backend.agent_memory import ActorMemoryService
    from backend.application.agents.harness_runtime import build_harness_runtime
    from backend.engine.models import EventType
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.eval.duel import BASELINE
    from backend.eval.provenance import model_decision
    from backend.eval.review import MetricsCalculator
    from backend.eval.review import _exile_ballot
    from backend.eval.speech_signals import speech_signals
    from scripts.experiments.ballot_futures import BallotStudy

    players = build_players(get_role_configuration(args.players), seed=seed)
    for player in players:
        player.id = str(player.seat)
    game = BallotStudy(seed=seed, players=players, game_id=f"benchmark-{seed}-{camp}")
    game.pace_phases = False
    game.day_reply_enabled = True
    # Model aliases must not enter the common lineup hash.
    lineup = duel._digest([(p.seat, p.role.value, p.name, p.persona) for p in players])
    config = model_config(args)
    simulated = config["provider"] == "fake"
    runtime = build_harness_runtime(players, config, stage_result=lambda *_: None)
    runtime.memory = ActorMemoryService()
    subjects = {p.id for p in players if p.alignment.value == camp}
    for p in players:
        runtime.profiles[p.id]["strategy_version"] = BASELINE
        if p.id not in subjects or simulated:
            runtime.harnesses[p.id].planner = duel.TablePlanner(seed * 100 + p.seat)
            p.model_name = BOT
    observers = observe_cloud(runtime, config, subjects, pacer)
    game.attach_decision_runtime(runtime)
    state = game.play()
    metrics = MetricsCalculator().compute(state)
    finish = next((e for e in reversed(state.events) if e.type == EventType.GAME_END), None)
    rows = state.decision_records
    own = [r for r in rows if r.player_id in subjects]
    calls = cloud_game_report(observers, own)
    observed = sum(model_decision(r.provider, r.metadata) and r.model_name == args.model for r in own)
    speeches = [e for e in state.events if e.type == EventType.CHAT_MESSAGE and e.visibility == "public"]
    risks = sum(
        "private_info_leak_risk"
        in speech_signals(e.payload["speech"], e.payload["actor_id"], [], [], day=e.day)["risk_flags"]
        for e in speeches
    )
    # A failed component cannot contribute an easier opponent to either arm.
    checks = {
        "incomplete": not finish or metrics.winner not in CAMPS or finish.payload.get("reason") == "max_days_reached",
        "no_actions": not own or len(own) == len(rows),
        "invalid": any(not r.is_valid for r in rows),
        "fallback": any(r.fallback_used for r in rows),
        "leak_flag": risks > 0,
        "unverified": (not simulated and observed != len(own))
        or cloud_unverified(calls, len(own))
        or any(
            r.metadata.get("strategy_version") != BASELINE
            or bool(r.metadata.get("simulated")) != (r.player_id not in subjects or simulated)
            for r in rows
        ),
    }
    seats = []
    for score in metrics.player_scores:
        pid = score.player_id
        if pid not in subjects:
            continue
        actions = [r for r in own if r.player_id == pid]
        spoke = any(e.payload.get("actor_id") == pid for e in speeches)
        voted = any(_exile_ballot(e) and e.payload.get("voter_id") == pid for e in state.events)
        skill = any(r.request in {"WOLF_TEAM_VOTE", "GUARD", "DIVINE", "SHOOT", "WITCH", "BOOM"} for r in actions)
        seats.append(
            {
                "seat": int(pid),
                "role": score.role,
                "actions": len(actions),
                "final": score.adjusted_final_score if actions else None,
                "process": score.process_score if actions else None,
                "role_task": 100 * score.role_task_score if actions else None,
                "speech": 100 * score.speech_score if spoke else None,
                "vote": 100 * score.vote_score if voted else None,
                "skill": 100 * score.skill_score if skill else None,
            }
        )
    return {
        "seed": seed,
        "camp": camp,
        "lineup": lineup,
        "score_version": metrics.metadata["score_version"],
        "winner": metrics.winner,
        "issues": [key for key, failed in checks.items() if failed],
        "seats": seats,
        "ballot_futures": game.futures(),
        "exits": exit_counts(state),
        **({"village_votes": village_votes(state)} if camp == "village" else {}),
        "cloud_calls": calls,
        "vote_preview": vote_preview_counts(own),
        "subject_decisions": len(own),
        "speech_turns": sum(r.parsed_action.get("action_type") == "talk" for r in own),
        "model_decisions": observed,
        "fallback_trace": duel._fallback_trace(rows),
        "opponent_decisions": len(rows) - len(own),
        "fallback_actions": sum(r.fallback_used for r in rows),
        "repair_actions": sum(bool(r.metadata.get("repair_used")) for r in own),
        "policy_changes": sum(bool(r.metadata.get("policy_overridden")) for r in own),
        "speech_rewrites": sum(
            bool(r.metadata.get("speech_rewritten") or r.metadata.get("speech_repetition_repaired")) for r in own
        ),
    }


def _write(path, data):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump({"checksum": duel._digest(data), **data}, f, sort_keys=True, allow_nan=False)
    Path(f.name).replace(path)


def _read(path):
    row = json.loads(path.read_text(encoding="utf-8"))
    if row.pop("checksum", None) != duel._digest(row):
        raise ValueError(f"Invalid checksum for {path.name}")
    return row


def _schedule(conditions):
    for i in range(conditions["pairs"]):
        for camp in CAMPS if i % 2 == 0 else reversed(CAMPS):
            yield conditions["seed"] + i, camp


def _resume(path, run_id, seed, camp):
    saved = _read(path)
    game = saved["game"]
    if saved["run"] != run_id or (game["seed"], game["camp"]) != (seed, camp):
        raise ValueError(f"{path.name} belongs to a different run")
    return game


def play(args):
    from backend.domains.werewolf.autonomy import AUTONOMOUS
    from backend.eval.duel import BASELINE

    # Include the bot's assets in both modes. Exclude port, output path, and model identity.
    fingerprint = duel._digest(
        [
            duel._fingerprint(SimpleNamespace(local_port=None)),
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            hashlib.sha256(Path(__file__).with_name("ballot_futures.py").read_bytes()).hexdigest(),
        ]
    )
    config = model_config(args)
    pacer = cloud_pacer(args)
    conditions = {
        "decision_policy": "table-bot" if config["provider"] == "fake" else AUTONOMOUS,
        **({"cloud_tpm": pacer.tpm} if pacer else {}),
        "players": args.players,
        "seed": args.seed,
        "pairs": args.pairs,
        "context_tokens": args.context_tokens,
        "temperature": 0,
        "request_timeout_seconds": 90,
        "strategy": BASELINE,
        "opponent": BOT,
        "simulated": config["provider"] == "fake",
        "provider": config["provider"],
        "max_retries": config.get("max_retries", 0),
        "speech_json_schema": os.getenv("DEEPSEEK_SPEECH_JSON_SCHEMA", "").strip().lower() == "true",
        "fingerprint": fingerprint,
    }
    header = {"conditions": conditions, "model": {"name": args.model or BOT, "revision": args.model_revision}}
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = args.output / "manifest.json"
    if manifest.exists():
        if _read(manifest) != header:
            raise ValueError("Output belongs to a different model or experiment")
    else:
        _write(manifest, header)
    games = []
    run_id = duel._digest(header)
    for seed, camp in _schedule(conditions):
        path = args.output / f"{seed}-{camp}.json"
        if path.exists():
            game = _resume(path, run_id, seed, camp)
        else:
            game = _game(args, seed, camp, pacer)
            _write(path, {"run": run_id, "game": game})
            print(
                f"seed={seed} camp={camp} model_actions={game['model_decisions']} issues={game['issues']}",
                file=sys.stderr,
                flush=True,
            )
        games.append(game)
    return {**header, "games": games}


def read_run(folder):
    header = _read(folder / "manifest.json")
    run_id = duel._digest(header)
    games = []
    for seed, camp in _schedule(header["conditions"]):
        path = folder / f"{seed}-{camp}.json"
        if path.exists():
            games.append(_resume(path, run_id, seed, camp))
    return {**header, "games": games}


def _paired(points):
    """Equal-weight seed means, with independent-seed Hoeffding bounds for B minus A."""
    by_seed = defaultdict(list)
    for seed, a, b in points:
        if a is not None and b is not None:
            by_seed[seed].append((a, b))
    n = len(by_seed)
    result = {"seeds": n, "pairs": sum(map(len, by_seed.values())), "a": None, "b": None, "delta": None, "ci95": None}
    if n:
        a, b = (fmean(fmean(p[i] for p in pts) for pts in by_seed.values()) for i in (0, 1))
        delta = b - a
        radius = 200 * sqrt(log(40) / (2 * n))
        result.update(
            a=round(a, 4),
            b=round(b, 4),
            delta=round(delta, 4),
            ci95=[round(max(-100, delta - radius), 4), round(min(100, delta + radius), 4)],
        )
    return result


def _groups(rows):
    return {
        key: {metric: _paired((seed, a[metric], b[metric]) for seed, a, b in seats) for metric in METRICS}
        for key, seats in sorted(rows.items())
    }


def compare(a, b):
    cond = a["conditions"]
    if cond != b["conditions"]:
        raise ValueError("Experiment conditions differ")
    if not cond["simulated"] and a["model"]["revision"] == b["model"]["revision"]:
        raise ValueError("Provide two distinct model revisions")
    schedule = set(_schedule(cond))
    games = {}
    diagnostics = {}
    versions = set()
    for side, run in (("a", a), ("b", b)):
        index = {(g["seed"], g["camp"]): g for g in run["games"]}
        if len(index) != len(run["games"]) or not set(index) <= schedule:
            raise ValueError("Duplicate or unexpected seed/camp")
        versions.update(g["score_version"] for g in index.values())
        games[side] = index
        diagnostics[side] = {
            "completed_games": len(index),
            "vote_preview": {
                key: sum(g.get("vote_preview", {}).get(key, 0) for g in index.values())
                for key in vote_preview_counts([])
            },
            "missing_preview_games": sum("vote_preview" not in g for g in index.values()),
            "cloud_calls": cloud_totals(g["cloud_calls"] for g in index.values() if g.get("cloud_calls")),
            **{
                k: sum(g[k] for g in index.values())
                for k in (
                    "subject_decisions",
                    "speech_turns",
                    "model_decisions",
                    "opponent_decisions",
                    "fallback_actions",
                    "repair_actions",
                    "policy_changes",
                    "speech_rewrites",
                )
            },
        }
    if len(versions) > 1 or (versions and not all(versions)):
        raise ValueError("Cannot mix scoring versions")
    roles, camps = defaultdict(list), defaultdict(list)
    wins = {camp: [] for camp in CAMPS}
    excluded, eligible = [], []
    for seed in range(cond["seed"], cond["seed"] + cond["pairs"]):
        issues = {}
        lineups = set()
        for side, index in games.items():
            for camp in CAMPS:
                game = index.get((seed, camp))
                reasons = game["issues"] if game else ["missing"]
                if reasons:
                    issues[f"{side}-{camp}"] = reasons
                if game:
                    lineups.add(game["lineup"])
        if len(lineups) > 1:
            raise ValueError("Mismatched role or persona lineup")
        if issues:
            excluded.append(
                {"seed": seed, "reasons": sorted({x for why in issues.values() for x in why}), "arms": issues}
            )
            continue
        eligible.append(seed)
        seen = set()
        for camp in CAMPS:
            left, right = (games[s][seed, camp] for s in ("a", "b"))
            wins[camp].append((seed, 100 * (left["winner"] == camp), 100 * (right["winner"] == camp)))
            for x, y in zip(left["seats"], right["seats"], strict=True):
                if x["seat"] in seen or (x["seat"], x["role"]) != (y["seat"], y["role"]):
                    raise ValueError("Mismatched or duplicate seat")
                seen.add(x["seat"])
                camps[camp].append((seed, x, y))
                roles[x["role"]].append((seed, x, y))
        if seen != set(range(1, cond["players"] + 1)):
            raise ValueError("Incomplete seat coverage")
    by_camp = _groups(camps)
    for camp in CAMPS:
        by_camp.setdefault(camp, {})["wins"] = _paired(wins[camp])
    status = "small_sample" if len(eligible) < 10 else "descriptive"
    if cond["simulated"]:
        status = "simulation"
    if not eligible:
        status = "no_eligible_seeds"
    return {
        "status": status,
        "models": {"a": a["model"], "b": b["model"]},
        "conditions": cond,
        "score_version": next(iter(versions), None),
        "eligible_seeds": eligible,
        "excluded": excluded,
        "diagnostics": diagnostics,
        "village_votes": {side: _village_summary(index, eligible) for side, index in games.items()},
        "balanced_win_rate": _paired(wins["wolf"] + wins["village"]),
        "camps": by_camp,
        "roles": _groups(roles),
        "method": [
            "A and B each play both camps against fixed bot opponents. This is not head-to-head.",
            "Model revisions are operator supplied. Scores include the harness, repairs and overrides.",
            "Only complete seeds with four clean games count. Diagnostics include excluded games.",
            "Village votes count verified decisive rounds of eligible village games. Flips affect only this round.",
            "Match seats by role and seat. Omit opportunities missing on either side. Average within seed first.",
            "All means use 0-100 units. Wins use distinct games. Deltas are B minus A, not relative changes.",
            "Pointwise 95% Hoeffding intervals assume independent retained seeds. Exploratory, no ranking or promotion.",
        ],
    }


def add_model_arguments(parser):
    route = parser.add_mutually_exclusive_group()
    route.add_argument("--local-port", type=int)
    route.add_argument(
        "--siliconflow", action="store_true", help="Use a supported cloud alias. Check current pricing first."
    )
    parser.add_argument("--model")
    parser.add_argument("--model-revision")
    parser.add_argument("--context-tokens", type=int, default=6000)
    parser.add_argument(
        "--cloud-tpm", type=int, help="Target tokens/min for a single SiliconFlow run, including replays"
    )


@contextmanager
def isolated_experiment(parser, args):
    if args.pairs < 1 or args.context_tokens < 1:
        parser.error("set positive --pairs and --context-tokens")
    if args.siliconflow:
        try:
            model_config(args)
        except ValueError as exc:
            parser.error(str(exc))
    elif args.local_port is not None:
        if (
            not 1 <= args.local_port <= 65535
            or not (args.model or "").strip()
            or not (args.model_revision or "").strip()
        ):
            parser.error("set --local-port 1..65535, --model and --model-revision together")
    elif args.model is not None or args.model_revision is not None:
        parser.error("model requires --local-port or --siliconflow")
    if "backend.db.database" in sys.modules:
        parser.error("start in a fresh Python process")
    logging.disable(logging.CRITICAL)
    with TemporaryDirectory(prefix="werewolf-experiment-") as folder:
        os.environ.update(
            AIWEREWOLF_SKIP_DOTENV="true",
            DATABASE_URL="",
            AIWEREWOLF_DB_URL="",
            AIWEREWOLF_SQLITE_PATH=str(Path(folder) / "unused.db"),
            REQUIRE_DB="false",
            SERVICE_EVENT_LOG="",
            _TEST_ALLOW_FAKE_LLM="true" if not args.model else "false",
            NO_PROXY="127.0.0.1",
            no_proxy="127.0.0.1",
            LLM_MAX_CONCURRENT_REQUESTS="1",
            LLM_MAX_RETRIES="1" if args.siliconflow else "0",
            LLM_TIMEOUT_SECONDS="90",
            STRATEGY_EMBEDDING_PROVIDER="hashing",
            STRATEGY_RERANK_PROVIDER="off",
        )
        yield


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("play")
    run.add_argument("--output", required=True, type=Path)
    run.add_argument("--players", choices=range(7, 13), type=int, default=7)
    run.add_argument("--seed", type=int, default=901)
    run.add_argument("--pairs", type=int, default=1)
    add_model_arguments(run)
    summary = commands.add_parser("compare")
    summary.add_argument("--a", required=True, type=Path)
    summary.add_argument("--b", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "compare":
        report = compare(read_run(args.a), read_run(args.b))
    else:
        with isolated_experiment(parser, args):
            report = play(args)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
