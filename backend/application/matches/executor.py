from __future__ import annotations

import logging
import os
import time
from typing import Any

from backend.application.agents.runtime import AgentRuntime
from backend.application.agents.runtime import LocalAgentRuntime
from backend.application.matches.decisions import MatchDecisionWriter
from backend.application.matches.repository import ClaimedMatchJob
from backend.application.matches.repository import MatchJobRepository
from backend.application.matches.spec import MatchExecutionSpec
from backend.core.telemetry import emit
from backend.db.database import init_db
from backend.engine.game import WerewolfGame
from backend.engine.models import ActionType
from backend.engine.models import Decision
from backend.engine.models import GameState
from backend.engine.models import Player
from backend.infrastructure.messaging.match_notifications import match_notifications
from backend.infrastructure.persistence.completion import complete_match_transaction
from backend.infrastructure.persistence.match_lease import MatchLease
from backend.infrastructure.persistence.match_state import checkpoint_decisions
from backend.infrastructure.persistence.match_state import get_match_checkpoint
from backend.infrastructure.persistence.match_state import recovery_decisions
from backend.infrastructure.persistence.match_state import save_decisions_batch
from backend.infrastructure.persistence.match_state import save_event
from backend.infrastructure.persistence.match_state import save_game_start
from backend.infrastructure.persistence.match_state import save_snapshot_and_checkpoint

logger = logging.getLogger(__name__)


def _sample_personas(count: int, seed: int | None) -> list[dict] | None:
    from backend.db.persona_db import sample_personas

    return sample_personas(count, seed=seed)


def persist_snapshot(
    state: GameState, *, job_id: str | None = None, worker_id: str | None = None, attempt: int | None = None
) -> None:
    moderator = state.snapshot(show_private=True)
    public = state.snapshot(show_private=False)
    seq = int(moderator.get("seq") or 0)
    save_snapshot_and_checkpoint(
        state.id,
        job_id=job_id,
        worker_id=worker_id,
        attempt=attempt,
        seq=seq,
        day=state.day,
        phase=state.phase.value,
        truth=moderator,
        public=public,
        cursor={
            "last_event_seq": seq,
            "phase": state.phase.value,
            "decision_count": len(state.decision_records),
            "decision_ids": [record.id for record in state.decision_records],
        },
    )
    match_notifications.publish(state.id, seq)


def restore_game_from_checkpoint(game: WerewolfGame, checkpoint: dict[str, Any] | None) -> bool:
    """Restore an executable game from the latest durable moderator snapshot."""
    if not checkpoint or str(checkpoint.get("status") or "running") in {"finished", "completed"}:
        return False
    truth_state = checkpoint.get("truth_state")
    if not isinstance(truth_state, dict) or not truth_state.get("id"):
        return False
    restored = GameState.from_moderator_snapshot(truth_state)
    cursor = dict(checkpoint.get("cursor") or {})
    # The sequence is advanced while constructing a request, before the next
    # observer checkpoint. Reconcile it with the last durably confirmed count.
    restored.decision_records = checkpoint_decisions(restored.id, cursor)
    restored.phase_cursor["__decision_sequence__"] = int(cursor.get("decision_count") or 0)
    game.state = restored
    return True


def build_game(
    *,
    seed: int,
    agent_type: str = "llm",
    player_count: int = 10,
    rule_pack_id: str = "wolfcha-default",
    phase_delay_ms: float = 0,
    max_days: int = 20,
    llm_config: dict[str, Any] | None = None,
    strategy_version: str | None = None,
    strategy_bias: dict[str, list[str]] | None = None,
    strategy_bias_by_role: dict[str, dict[str, list[str]]] | None = None,
    game_id: str | None = None,
    players=None,
    sampled_personas: list[dict] | None = None,
    agent_runtime: AgentRuntime | None = None,
    day_reply_enabled: bool = False,
    decision_replayer=None,
) -> WerewolfGame:
    runtime = agent_runtime or LocalAgentRuntime()
    game = prepare_game(
        seed=seed,
        player_count=player_count,
        rule_pack_id=rule_pack_id,
        phase_delay_ms=phase_delay_ms,
        max_days=max_days,
        game_id=game_id,
        players=players,
        sampled_personas=sampled_personas,
        strategy_version=strategy_version,
        strategy_bias=strategy_bias,
        strategy_bias_by_role=strategy_bias_by_role,
    )
    runtime_config = {"type": agent_type, "seed": seed, **(llm_config or {})}
    runtime_config.setdefault("strategy_bias", strategy_bias or {})
    if strategy_version:
        runtime_config.setdefault("strategy_version", strategy_version)
    if strategy_bias_by_role:
        role_models = dict(runtime_config.get("role_models") or {})
        for role, bias in strategy_bias_by_role.items():
            role_models[role] = {**dict(role_models.get(role) or {}), "strategy_bias": bias}
        runtime_config["role_models"] = role_models
    game.day_reply_enabled = day_reply_enabled
    game.decision_replayer = decision_replayer
    runtime.attach(game, runtime_config)
    return game


def prepare_game(
    *,
    seed: int,
    player_count: int = 10,
    rule_pack_id: str = "wolfcha-default",
    phase_delay_ms: float = 0,
    max_days: int = 20,
    game_id: str | None = None,
    players=None,
    sampled_personas: list[dict] | None = None,
    strategy_version: str | None = None,
    strategy_bias: dict[str, list[str]] | None = None,
    strategy_bias_by_role: dict[str, dict[str, list[str]]] | None = None,
) -> WerewolfGame:
    del rule_pack_id
    init_db()
    game = WerewolfGame(
        players=players,
        seed=seed,
        player_count=player_count,
        max_days=max_days,
        phase_delay_ms=phase_delay_ms,
        sampled_personas=sampled_personas,
        strategy_version=strategy_version,
        strategy_bias=strategy_bias,
        strategy_bias_by_role=strategy_bias_by_role,
        persona_sampler=_sample_personas,
        on_game_start=save_game_start,
        on_game_end=None,
        on_event=save_event,
        on_decision_persist=save_decisions_batch,
        on_decisions_flush=save_decisions_batch,
        on_post_game=None,
        game_id=game_id,
    )
    return game


class MatchExecutor:
    """Own one claimed AI match from setup through durable completion."""

    def __init__(
        self,
        repository: MatchJobRepository,
        *,
        worker_id: str,
        agent_runtime: AgentRuntime | None = None,
        lease_seconds: int = 600,
    ) -> None:
        self.repository = repository
        self.worker_id = worker_id
        self.agent_runtime = agent_runtime
        self.lease_seconds = lease_seconds

    def execute(self, job: ClaimedMatchJob) -> GameState:
        started = time.perf_counter()
        emit("match.claimed", match_id=job.game_id, job_id=job.id, attempt=job.attempts)
        spec = MatchExecutionSpec.from_dict(job.payload)
        if spec.match_id != job.game_id:
            raise ValueError(f"Job match_id mismatch: {job.game_id} != {spec.match_id}")
        if any(not bool(player.get("is_ai", True)) for player in spec.players):
            raise ValueError("Match Worker currently accepts AI-only matches")

        lease = MatchLease(job.id, self.worker_id, job.attempts)
        decisions = MatchDecisionWriter(job.game_id, lease)
        checkpoint = get_match_checkpoint(spec.match_id)
        history = recovery_decisions(spec.match_id) if checkpoint else {}
        prefix = (checkpoint or {}).get("truth_state", {}).get("events", [])

        def decision_replayer(request_id: str, player: Player, request: str) -> list[Decision] | None:
            records = history.pop(request_id, None)
            if not records:
                if len(game.state.events) < len(prefix):
                    raise RuntimeError("Missing recorded action before checkpoint")
                return None
            replayed = []
            for record in records:
                if (
                    record.player_id != player.id
                    or record.phase != game.state.phase.value
                    or record.day != game.state.day
                ):
                    raise RuntimeError("Decision does not match checkpoint actor or phase")
                action = record.parsed_action
                replayed.append(
                    Decision(
                        actor_id=player.id,
                        action_type=ActionType(action["action_type"]),
                        target_id=action.get("target_id"),
                        speech=action.get("speech"),
                        reasoning=str(action.get("reasoning") or ""),
                        metadata=dict(record.metadata),
                    )
                )
            return replayed

        game = build_game(
            seed=spec.seed,
            agent_type=spec.agent_type,
            player_count=spec.player_count,
            rule_pack_id=spec.rule_pack_id,
            phase_delay_ms=spec.phase_delay_ms,
            llm_config={**spec.llm_config, "decision_policy": spec.decision_policy},
            day_reply_enabled=spec.day_reply_enabled,
            game_id=spec.match_id,
            players=spec.build_players(),
            sampled_personas=spec.personas,
            agent_runtime=self.agent_runtime or LocalAgentRuntime(stage_result=decisions.stage),
            strategy_bias_by_role=job.payload.get("recall_by_role"),
            strategy_version="advice-v2" if job.payload.get("recall_by_role") else None,
            decision_replayer=decision_replayer,
        )

        # Preparation already owns the roster. A worker must not delete and recreate it.
        game.on_game_start = None
        game.on_decision_persist = decisions.save
        game.on_event = None  # New events commit with their matching snapshots, not before.
        if prefix:
            # Snapshots may fall between applying an action and marking a phase complete.
            # Rebuild the call stack from the frozen roster and durable actions. Publish only the suffix.
            game.replay_audits = history.copy()

            def verify_event(mid, seq, event):
                if seq > len(prefix):
                    return
                old = prefix[seq - 1]
                current = event.to_dict()
                for field in ("day", "phase", "type", "visibility", "visible_to", "payload"):
                    if old.get(field) != current.get(field):
                        raise RuntimeError(f"Recorded event diverged at sequence {seq} field {field}")
                event.id = old["id"]
                event.ts = old["ts"]

            game.on_event = verify_event
            emit("match.recovering", match_id=job.game_id, job_id=job.id, count=len(prefix))

        winning_snapshot = None

        def observe(state: GameState) -> None:
            nonlocal winning_snapshot
            if len(state.events) <= len(prefix):
                return
            if state.winner:
                # The winner event and final phase must only be visible after the same
                # commit that enqueues post-game work and the broker notification.
                if winning_snapshot is None:
                    winning_snapshot = (state.snapshot(show_private=True), state.snapshot(show_private=False))
                return
            persist_snapshot(state, job_id=job.id, worker_id=self.worker_id, attempt=job.attempts)
            while (
                self.repository.heartbeat(
                    job.id, self.worker_id, lease_seconds=self.lease_seconds, attempt=job.attempts
                )
                == "paused"
            ):
                time.sleep(0.5)
            progress()

        game.observer = observe
        with self.repository.keep_alive(
            job,
            self.worker_id,
            lease_seconds=self.lease_seconds,
            turn_seconds=game.decision_runtime.deadline_ms / 1000,
        ) as progress:
            # A sealed vote can span several provider slots with no public event in between.
            game.on_decision_progress = progress
            state = game.play()
        if history or len(state.events) < len(prefix):
            raise RuntimeError("Recovered match does not cover all persisted actions")
        complete_match_transaction(
            state, job_id=job.id, worker_id=self.worker_id, attempt=job.attempts, winning_snapshot=winning_snapshot
        )
        emit(
            "match.completed",
            match_id=state.id,
            job_id=job.id,
            count=len(state.decision_records),
            elapsed_ms=round((time.perf_counter() - started) * 1000),
        )
        final_snapshot = state.snapshot(show_private=True)
        match_notifications.publish(state.id, int(final_snapshot.get("seq") or len(state.events)))
        logger.info("Match %s completed with winner=%s", state.id, state.winner.value if state.winner else None)
        return state


def worker_poll_interval() -> float:
    return max(0.1, float(os.getenv("MATCH_WORKER_POLL_SECONDS", "1")))
