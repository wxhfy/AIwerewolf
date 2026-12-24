"""One isolated mirrored arena game. No application database or learning writes."""

import argparse
import json
import sys
import threading
from collections import Counter
from types import SimpleNamespace

from scripts.experiments import track_b_model_pair as pair


class StopMatch(RuntimeError):
    pass


def compact_messages(messages):
    """Keep the full local audit manifest out of the outbound decision prompt."""
    prefix = "AIWEREWOLF_HARNESS_DECISION\n"
    result = []
    for message in messages:
        content = message.get("content")
        if message.get("role") == "user" and isinstance(content, str) and content.startswith(prefix):
            payload = json.loads(content[len(prefix) :])
            payload.pop("context_manifest", None)
            message = {**message, "content": prefix + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}
        result.append(message)
    return result


class Meter:
    """Serialize metering so repairs and parallel seats share a single allowance."""

    def __init__(self, limit):
        self.limit = limit
        self.used = 0
        self.reason = None
        self.lock = threading.Lock()

    def check(self, *_):
        if self.reason:
            raise StopMatch(self.reason)

    def complete(self, client, messages, **params):
        with self.lock:
            self.check()
            if self.used >= self.limit:
                self.reason = "budget"
                self.check()
            try:
                result = client.complete(compact_messages(messages), **params)
            except Exception:
                self.reason = "provider"
                raise
            if not isinstance(result, dict) or result.get("model") != client.model:
                self.reason = "identity"
                self.check()
            usage = result.get("usage")
            tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(tokens) is not int or tokens <= 0:
                self.reason = "usage"
                self.check()
            self.used += tokens
            return result


def alternatives(point, votes):
    from backend.engine.voting import top_targets
    from backend.engine.voting import vote_weight
    from backend.engine.voting import weighted_tally

    def result(ballots):
        counts = weighted_tally(ballots, lambda v: vote_weight(point, v))
        return {"leaders": top_targets(counts), "weight": max(counts.values(), default=0)}

    pool = point.pk_targets or [p.id for p in point.alive_players]
    return {
        "actual": result(votes),
        "changes": {v: {t: result({**votes, v: t}) for t in pool if t not in {v, old}} for v, old in votes.items()},
    }


def decision_counts(records, mapping):
    """A single harness choice can produce multiple engine actions, e.g. save and poison."""
    seen = set()
    decisions, actions = Counter(), Counter()
    for record in records:
        name = mapping[record.player_id]
        actions[name] += 1
        request = record.metadata.get("harness_request_id")
        key = (record.player_id, request)
        if not request or key not in seen:
            decisions[name] += 1
            seen.add(key)
    return decisions, actions


def play(job, *, planner_factory=None):
    from backend.agent_memory import ActorMemoryService
    from backend.application.agents.harness_runtime import build_harness_runtime
    from backend.engine.models import EventType
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.eval.provenance import model_decision
    from backend.eval.studio_skills import diagnose
    from scripts.experiments.ballot_futures import BallotStudy
    from scripts.experiments.track_c_duel import TablePlanner

    seed = job["seed"]
    teams = job["teams"]
    if planner_factory is not None and any(name in pair.CLOUD_MODELS for name in teams.values()):
        raise ValueError("External planners cannot supply a provider-verified match")
    players = build_players(get_role_configuration(job["players"]), seed=seed)
    for p in players:
        p.id = str(p.seat)
    lineup = [{"seat": p.seat, "role": p.role.value, "camp": p.alignment.value} for p in players]
    mapping = {p.id: teams[p.alignment.value] for p in players}
    configs = {name: pair.model_config(args(name)) for name in teams.values()}
    config = {**configs[teams["wolf"]], "role_models": {p.role.value: configs[mapping[p.id]] for p in players}}
    game = BallotStudy(seed=seed, players=players, game_id=f"arena-{seed}")
    game.pace_phases = False
    game.day_reply_enabled = True
    meter = Meter(job.get("remaining", 200000)) if config["provider"] == "siliconflow" else None
    runtime = build_harness_runtime(players, config, stage_result=meter.check if meter else lambda *_: None)
    runtime.memory = ActorMemoryService()
    for p in players:
        name = mapping[p.id]
        if planner_factory is not None:
            runtime.harnesses[p.id].planner = planner_factory(name, p.id)
            p.model_name = name
        elif name in ("v6", "v7"):
            runtime.harnesses[p.id].planner = TablePlanner(seed * 100 + p.seat, int(name[1]))
            p.model_name = name
        elif name.startswith("wasm:"):
            from scripts.experiments.studio_wasm import WasmPlanner

            runtime.harnesses[p.id].planner = WasmPlanner(job["modules"][name], job["revisions"][name])
            p.model_name = name
        elif name.startswith("agent:"):
            from scripts.experiments.studio_plugin import LocalPlanner

            runtime.harnesses[p.id].planner = LocalPlanner(name, seed * 100 + p.seat, job["revisions"][name])
            p.model_name = name
    observers = {
        name: pair.observe_cloud(runtime, configs[name], {pid for pid, n in mapping.items() if n == name}, meter)
        for name in teams.values()
    }
    game.attach_decision_runtime(runtime)
    try:
        state = game.play()
        if meter:
            meter.check()
    except StopMatch as exc:
        return {"stopped": str(exc), "tokens": meter.used}
    end = next((e for e in reversed(state.events) if e.type == EventType.GAME_END), None)
    issues = set()
    if any(getattr(h.planner, "failed", False) for h in runtime.harnesses.values()):
        issues.add("agent_error")
    if not end or end.payload.get("reason") == "max_days_reached" or not state.winner:
        issues.add("incomplete")
    receipts = {}
    for name, clients in observers.items():
        if clients:
            rows = [r for r in state.decision_records if mapping[r.player_id] == name]
            report = pair.cloud_game_report(clients, rows)
            if not report or pair.cloud_unverified(report, len(rows)):
                issues.add("unverified")
            receipts[name] = report
    decisions, actions = decision_counts(state.decision_records, mapping)
    for r in state.decision_records:
        name = mapping[r.player_id]
        if not r.is_valid or r.fallback_used:
            issues.add("fallback")
        if name in pair.CLOUD_MODELS and (
            not model_decision(r.provider, r.metadata) or r.model_name != name or r.provider != "siliconflow"
        ):
            issues.add("unverified")
    if set(actions) != set(teams.values()):
        issues.add("missing")
    wolves = {p.id for p in players if p.alignment.value == "wolf"}
    rounds = []
    for (day, pk), point in game.ballots.items():
        votes = {k: v for k, v in point.votes.items() if v}
        good = [t for v, t in votes.items() if v not in wolves]
        rounds.append(
            {
                "day": day,
                "pk": pk,
                "votes": votes,
                "preview": alternatives(point, votes),
                "wolf_available": bool(wolves.intersection(point.pk_targets or [p.id for p in point.alive_players])),
                "total": len(good),
                "hits": sum(t in wolves for t in good),
                "focus": max((good.count(w) for w in wolves), default=0),
            }
        )
    speeches = [
        {"seat": int(e.payload["actor_id"]), "day": e.day, "phase": e.phase.value, "text": e.payload["speech"]}
        for e in state.events
        if e.type == EventType.CHAT_MESSAGE
        and e.visibility == "public"
        and e.payload.get("actor_id") in mapping
        and e.payload.get("speech")
    ]
    # Settlement and provider verification are complete. Optional replay analysis
    # must not invalidate a paid match or trigger another model call.
    try:
        futures = game.futures() if not issues else {"cases": []}
        skills = diagnose(game.ballots, wolves, mapping, futures["cases"], seed) if not issues else {}
        diagnostic_error = False
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, ArithmeticError, RuntimeError):
        futures = {"cases": []}
        skills = None
        diagnostic_error = True
    return {
        "seed": seed,
        "teams": teams,
        "lineup": lineup,
        "speeches": speeches,
        "end_reason": end.payload.get("reason") if end else None,
        "winner": state.winner.value if state.winner else None,
        "issues": sorted(issues),
        "actions": actions,
        "decisions": decisions,
        "receipts": receipts,
        "rounds": rounds,
        "branches": futures["cases"],
        "skills": skills,
        "diagnostic_error": diagnostic_error,
        "policy": futures.get("policy"),
        "days": state.day,
    }


def args(name):
    cloud = name in pair.CLOUD_MODELS
    return SimpleNamespace(
        model=name if cloud else None,
        siliconflow=cloud,
        model_revision="provider-default" if cloud else None,
        local_port=None,
        pairs=1,
        context_tokens=8192,
    )


if __name__ == "__main__":
    if "--batch" in sys.argv:
        with pair.isolated_experiment(argparse.ArgumentParser(), args("v6")):
            for line in sys.stdin:
                job = json.loads(line)
                if not set(job["teams"].values()) <= {"v6", "v7"}:
                    raise ValueError
                print(json.dumps(play(job), ensure_ascii=False), flush=True)
        raise SystemExit
    job = json.load(sys.stdin)
    with pair.isolated_experiment(argparse.ArgumentParser(), args(job["teams"]["wolf"])):
        from scripts.experiments import studio_responses

        if job["teams"]["wolf"].startswith(studio_responses.PREFIX):
            game = studio_responses.play(job, play)
        else:
            game = play(job)
        print(json.dumps(game, ensure_ascii=False))
