"""Commit each accepted model decision with its trace and actor memory under one lease."""

from __future__ import annotations

from threading import Lock

from backend.agent_harness.contracts import DecisionRequest
from backend.agent_harness.contracts import HarnessResult
from backend.agent_memory.models import ActorMemoryState
from backend.agent_memory.repository import SqlActorMemoryRepository
from backend.application.agents.harness_event_repository import SqlHarnessEventRepository
from backend.db.database import SessionLocal
from backend.db.transactions import write_transaction
from backend.infrastructure.persistence.match_lease import MatchLease
from backend.infrastructure.persistence.match_state import persist_decisions


class MatchDecisionWriter:
    """One per execution. Simultaneous responses are staged until mapped by the game engine."""

    def __init__(self, game_id: str, lease: MatchLease):
        self.game_id = game_id
        self.lease = lease
        self._lock = Lock()
        self._results: dict[str, tuple[DecisionRequest, HarnessResult, ActorMemoryState]] = {}

    def stage(self, request: DecisionRequest, result: HarnessResult, memory: ActorMemoryState) -> None:
        # In one simultaneous group each seat acts once. The engine cannot issue the next
        # request to that actor until its previous response is committed.
        with self._lock:
            self._results[request.request_id] = request, result, memory

    def save(self, decisions: list[dict]) -> int:
        with write_transaction(SessionLocal) as db:
            self.lease.lock(db, self.game_id)
            for decision in decisions:
                if decision["game_id"] != self.game_id:
                    raise RuntimeError("Decision belongs to another match")
                staged = self._results.pop(decision.get("request_id"), None)
                if staged:
                    request, result, memory = staged
                    if request.episode_id != self.game_id or request.actor.actor_id != decision["player_id"]:
                        raise RuntimeError("Decision does not match the responding actor")
                    SqlHarnessEventRepository.persist(db, request, result.events)
                    SqlActorMemoryRepository.persist(db, memory)
            inserted = persist_decisions(db, decisions)
            if inserted != len(decisions):
                # Committed actions must be restored through replay, never silently replaced.
                raise RuntimeError("Cannot overwrite a previously committed decision")
            return inserted
