"""Measure how hiding only teammates' proposed targets changes a local model's choice."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import ActionSpace
from backend.agent_harness.contracts import ActorRef
from backend.agent_harness.contracts import DecisionPoint
from backend.agent_harness.contracts import DecisionRequest
from backend.agent_harness.contracts import HarnessBudget
from backend.agent_harness.contracts import InformationState
from backend.agent_harness.contracts import MemoryScope
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.domains.werewolf.planner import model_options


class PackPlanner(LLMActionPlanner):
    """Mask after pruning so the hidden arm cannot reclaim space for additional facts."""

    def __init__(self, client, *, reveal: bool, reverse_options: bool = False):
        super().__init__(client, temperature=0)
        self.reveal = reveal
        self.reverse_options = reverse_options

    def _prompt_payload(self, request, context, **kwargs):
        if request.decision_point.kind != "werewolf.wolf_team_vote":
            raise ValueError("Expected a wolf night vote")
        # Freeze the model-visible timer, leaving the actual harness deadline in force.
        stable = replace(context, remaining_ms=request.budget.deadline_ms)
        payload = super()._prompt_payload(request, stable, **kwargs)
        frame = payload["decision_context"]["current_task"]["decision_frame"]
        if not frame.get("proposals"):
            raise ValueError("Expected a proposal in the final prompt")
        if self.reverse_options:
            payload["action_options"].reverse()
        if not self.reveal:
            frame["proposals"] = []
        return payload


def restore_request(data: dict) -> DecisionRequest:
    data = dict(data)
    for key, cls in (
        ("actor", ActorRef),
        ("decision_point", DecisionPoint),
        ("memory_scope", MemoryScope),
        ("information_state", InformationState),
        ("budget", HarnessBudget),
    ):
        data[key] = cls(**data[key])
    data["action_space"] = ActionSpace(tuple(ActionOption(**o) for o in data["action_space"]))
    for key in ("skill_scope", "tool_scope", "policy_tags"):
        data[key] = frozenset(data[key])
    return DecisionRequest(**data)


def samples(paths):
    """Read a finished snapshot from each isolated SQLite file, deduplicating repeated requests."""
    seen = set()
    for path in paths:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for (raw,) in db.execute("""
                SELECT json_extract(payload,'$.request') FROM agent_harness_events
                WHERE event_type='run.started' AND game_id=(
                    SELECT id FROM games WHERE status='finished' ORDER BY created_at DESC, id DESC LIMIT 1
                ) AND json_extract(payload,'$.request.decision_point.kind')='werewolf.wolf_team_vote'
                ORDER BY created_at,id
            """):
                req = restore_request(json.loads(raw))
                if req.request_id in seen or not req.information_state.observation.get("pack_proposals"):
                    continue
                seen.add(req.request_id)
                yield req


def compare_order(requests, choose):
    """Compare the same vote with the available targets presented in reverse order."""
    return _paired(requests, lambda req, reveal: choose(req, reverse_options=not reveal), order=True)


def compare(requests, choose):
    return _paired(requests, choose, order=False)


def _paired(requests, choose, *, order):
    counts = Counter(opportunities=0, valid_pairs=0, excluded=0)
    games = set()
    for index, req in enumerate(requests):
        games.add(req.episode_id)
        counts["opportunities"] += 1
        obs = req.information_state.observation
        targets = {p["target_seat"] for p in obs["pack_proposals"]}
        seats = {p["id"]: p["seat"] for p in obs["players"]}
        options = [seats[o.parameters["target_id"]] for o in model_options(req)]
        legal = set(options)
        if not targets <= legal:
            raise ValueError("Recorded proposal outside the actor's legal choices")
        if order and len(legal) < 2:
            counts["excluded"] += 1
            continue
        arms = (True, False)
        choices = [choose(req, reveal=arm) for arm in (arms if index % 2 == 0 else reversed(arms))]
        shown, hidden = choices if index % 2 == 0 else reversed(choices)
        if shown not in legal or hidden not in legal:
            counts["excluded"] += 1
            continue
        counts["valid_pairs"] += 1
        counts["changed"] += shown != hidden
        counts["proposal_includes_first"] += options[0] in targets
        if order:
            counts["first_original"] += shown == options[0]
            counts["first_reversed"] += hidden == options[-1]
            counts["followed_first_both"] += shown == options[0] and hidden == options[-1]
            counts["matched_original"] += shown in targets
            counts["matched_reversed"] += hidden in targets
            continue
        counts["matched_shown"] += shown in targets
        counts["matched_hidden"] += hidden in targets
        counts["towards_proposal"] += shown in targets and hidden not in targets
        counts["away_from_proposal"] += hidden in targets and shown not in targets
    return {"games": len(games), **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path, nargs="+")
    parser.add_argument("--local-port", required=True, type=int)
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--probe-order", action="store_true", help="Keep proposals visible and only reverse action options"
    )
    args = parser.parse_args()
    if not 1 <= args.local_port <= 65535:
        parser.error("Invalid local port")
    logging.disable(logging.CRITICAL)
    os.environ.update(AIWEREWOLF_SKIP_DOTENV="true", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    from backend.agent_harness import AgentHarness
    from backend.llm import create_client

    url = f"http://127.0.0.1:{args.local_port}/v1"
    client = create_client(
        provider="deepseek", model=args.model, base_url=url, api_key="local", max_retries=0, timeout=165
    )
    if client.base_url.rstrip("/") != url:
        raise RuntimeError("Expected loopback provider")

    def choose(req, *, reveal=True, reverse_options=False):
        req = replace(req, budget=replace(req.budget, deadline_ms=180_000))
        result = AgentHarness(PackPlanner(client, reveal=reveal, reverse_options=reverse_options)).run(req)
        action = result.action
        if (
            not action
            or result.status != "completed"
            or any(
                action.metadata.get(key)
                for key in ("policy_overridden", "fallback", "fallback_used", "safe_degradation_used")
            )
        ):
            return None
        seats = {p["id"]: p["seat"] for p in req.information_state.observation["players"]}
        return seats.get(action.parameters.get("target_id"))

    design = "option-order-v1" if args.probe_order else "post-pruning-mask-v1"
    result = (compare_order if args.probe_order else compare)(samples(args.snapshots), choose)
    print(json.dumps({"model": args.model, "design": design, **result}, indent=2))


if __name__ == "__main__":
    main()
