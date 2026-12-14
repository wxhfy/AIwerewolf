from __future__ import annotations

from typing import Any

from backend.db.database import SessionLocal
from backend.db.models import AgentDecision
from backend.db.models import AgentVersion
from backend.db.models import Game
from backend.db.models import GameEvent
from backend.db.models import GameSnapshot
from backend.db.models import MatchCheckpoint
from backend.db.models import MatchJob
from backend.db.models import Player
from backend.db.models import Vote
from backend.engine.models import Alignment
from backend.engine.models import DecisionAudit
from backend.engine.models import GameState
from backend.engine.models import Role
from backend.infrastructure.persistence.common import _WOLF_ROLES
from backend.infrastructure.persistence.common import _clean
from backend.infrastructure.persistence.common import _comparable_utc
from backend.infrastructure.persistence.common import _now


def _ensure_agent_version(
    db,
    version: str,
    *,
    parent_id: str | None = None,
    notes: str = "",
) -> AgentVersion:
    """Create a Track C agent version row when strategy versions are first used."""
    normalized = str(version or "v1").strip() or "v1"
    row = db.query(AgentVersion).filter(AgentVersion.name == normalized).first()
    if row is None:
        row = AgentVersion(
            name=normalized,
            agent_type="llm",
            model_name="",
            prompt_version=normalized,
            config={"track": "C", "strategy_version": normalized},
            parent_version_id=parent_id,
            notes=notes,
        )
        db.add(row)
        db.flush()
    elif parent_id and not row.parent_version_id and row.id != parent_id:
        row.parent_version_id = parent_id
        db.flush()
    return row


def _seat_of(players, player_id: str | None) -> int | None:
    if not player_id:
        return None
    for p in players:
        if getattr(p, "id", None) == player_id:
            return getattr(p, "seat_no", None)
    return None


def _speech_tag(content: dict) -> str:
    if content.get("last_words"):
        return "LAST"
    if content.get("badge_campaign"):
        return "BADGE"
    if content.get("pk_speech"):
        return "PK"
    return ""


def _alignment_for_role(role: str) -> Alignment:
    return Alignment.WOLF if role in _WOLF_ROLES else Alignment.VILLAGE


def _coerce_role(role: str) -> Role:
    try:
        return Role(role)
    except ValueError:
        return Role.VILLAGER


def save_game_start(state: GameState, model_name: str = "", prompt_version: str = "v1") -> Game:
    with SessionLocal() as db, db.begin():
        return persist_game_start(db, state, model_name, prompt_version)


def persist_game_start(db, state: GameState, model_name: str = "", prompt_version: str = "v1") -> Game:
    game = db.query(Game).filter(Game.id == state.id).first()
    if game is None:
        game = Game(
            id=state.id,
            status="running",
            current_day=state.day,
            current_phase=state.phase.value,
            seed=str(getattr(state, "seed", "")),
            started_at=_now(),
        )
        db.add(game)
        db.flush()
    else:
        game.status = "running" if game.status != "finished" else game.status
        game.current_day = state.day
        game.current_phase = state.phase.value
        if not game.started_at:
            game.started_at = _now()
        db.query(Player).filter(Player.game_id == state.id).delete()
    for p in state.players:
        db.add(
            Player(
                id=p.id,
                game_id=state.id,
                seat_no=p.seat,
                name=p.name,
                role=p.role.value,
                is_ai=p.is_ai,
                agent_type=p.agent_type,
                model_name=p.model_name or model_name,
                prompt_version=p.prompt_version or prompt_version,
                is_alive=p.alive,
            )
        )
    return game


def set_game_status(game_id: str, status: str) -> None:
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        if game is None:
            raise KeyError(game_id)
        if game.status != "finished":
            game.status = status
        db.commit()
    finally:
        db.close()


def save_event(game_id: str, seq: int, event: GameEvent) -> None:
    db = SessionLocal()
    try:
        existing = db.query(GameEvent).filter(GameEvent.game_id == game_id, GameEvent.seq == seq).first()
        if existing is not None:
            return
        payload = _clean(event.payload) if isinstance(event.payload, dict) else {}
        db.add(
            GameEvent(
                id=event.id,
                game_id=game_id,
                seq=seq,
                ts=float(event.ts or 0.0),
                day=event.day,
                phase=event.phase.value if hasattr(event.phase, "value") else str(event.phase),
                event_type=event.type.value if hasattr(event.type, "value") else str(event.type),
                actor_id=payload.get("actor_id") or payload.get("player_id") or payload.get("voter_id"),
                target_id=payload.get("target_id"),
                visibility=event.visibility,
                content=payload,
            )
        )
        db.commit()
    finally:
        db.close()


def save_decisions_batch(decisions: list[dict]) -> int:
    """Batch-insert multiple agent decisions in a single transaction.

    Uses executemany-style insert for performance. Each decision dict must
    contain game_id, player_id, day, phase, observation, parsed_action, raw_output
    plus optional v2 DecisionTrace fields.

    Returns the number of rows inserted.
    """
    if not decisions:
        return 0
    db = SessionLocal()
    try:
        decision_ids = [str(d.get("id")) for d in decisions if d.get("id")]
        existing_ids = {row[0] for row in db.query(AgentDecision.id).filter(AgentDecision.id.in_(decision_ids)).all()}
        request_ids = [str(d.get("request_id")) for d in decisions if d.get("request_id")]
        existing_request_ids = {
            (rid, (parsed or {}).get("action_type"))
            for rid, parsed in db.query(AgentDecision.request_id, AgentDecision.parsed_action).filter(
                AgentDecision.request_id.in_(request_ids)
            )
        }
        rows = []
        for d in decisions:
            decision_id = str(d.get("id") or "")
            request_id = str(d.get("request_id") or "")
            if (decision_id and decision_id in existing_ids) or (
                request_id and (request_id, (d.get("parsed_action") or {}).get("action_type")) in existing_request_ids
            ):
                continue
            rows.append(
                AgentDecision(
                    id=decision_id or None,
                    request_id=request_id or None,
                    game_id=d["game_id"],
                    player_id=d["player_id"],
                    day=d.get("day", 0),
                    phase=str(d.get("phase", "")),
                    observation=d.get("observation", {}),
                    legal_actions=d.get("legal_actions", []),
                    prompt_version=str(d.get("prompt_version", "v1") or "v1"),
                    raw_output=str(d.get("raw_output", "") or ""),
                    parsed_action=d.get("parsed_action", {}),
                    is_valid=bool(d.get("is_valid", True)),
                    error_type=d.get("error_type"),
                    latency_ms=d.get("latency_ms"),
                    prompt_tokens=d.get("prompt_tokens"),
                    completion_tokens=d.get("completion_tokens"),
                    candidate_actions=d.get("candidate_actions", []),
                    visible_facts=d.get("visible_facts", []),
                    confidence=d.get("confidence"),
                    prompt_hash=d.get("prompt_hash"),
                    cost_usd=d.get("cost_usd"),
                    model_name=d.get("model_name"),
                    provider=d.get("provider"),
                    decision_metadata={
                        **(d.get("metadata", {}) if isinstance(d.get("metadata"), dict) else {}),
                        "fallback": d.get("fallback_used", False),
                        "fallback_reason": d.get("fallback_reason"),
                    },
                )
            )
        db.bulk_save_objects(rows)
        db.commit()
        return len(rows)
    finally:
        db.close()


def save_decision(
    game_id: str,
    player_id: str,
    day: int,
    phase: str,
    observation: dict,
    action: dict,
    raw: str,
    latency_ms: int | None = None,
    *,
    candidate_actions: list | None = None,
    visible_facts: list | None = None,
    confidence: float | None = None,
    prompt_hash: str | None = None,
    cost_usd: float | None = None,
    model_name: str | None = None,
    provider: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> None:
    db = SessionLocal()
    try:
        db.add(
            AgentDecision(
                game_id=game_id,
                player_id=player_id,
                day=day,
                phase=phase,
                observation=observation,
                legal_actions=[],
                parsed_action=action,
                raw_output=raw,
                latency_ms=latency_ms,
                # v2 DecisionTrace fields
                candidate_actions=candidate_actions or [],
                visible_facts=visible_facts or [],
                confidence=confidence,
                prompt_hash=prompt_hash,
                cost_usd=cost_usd,
                model_name=model_name,
                provider=provider,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        )
        db.commit()
    finally:
        db.close()


def save_vote(game_id: str, day: int, voter_id: str, target_id: str) -> None:
    db = SessionLocal()
    try:
        db.add(Vote(game_id=game_id, day=day, voter_id=voter_id, target_id=target_id))
        db.commit()
    finally:
        db.close()


def save_snapshot(game_id: str, seq: int, day: int, phase: str, truth: dict, public: dict) -> None:
    db = SessionLocal()
    try:
        existing = db.query(GameSnapshot).filter(GameSnapshot.game_id == game_id, GameSnapshot.seq == seq).first()
        if existing is not None:
            existing.day = day
            existing.phase = phase
            existing.truth_state = truth
            existing.public_state = public
        else:
            db.add(
                GameSnapshot(
                    game_id=game_id,
                    seq=seq,
                    day=day,
                    phase=phase,
                    truth_state=truth,
                    public_state=public,
                )
            )
        db.commit()
    finally:
        db.close()


def save_snapshot_and_checkpoint(
    game_id: str,
    *,
    job_id: str | None,
    worker_id: str | None = None,
    seq: int,
    day: int,
    phase: str,
    truth: dict,
    public: dict,
    cursor: dict[str, Any] | None = None,
) -> None:
    """Persist the read model and recovery cursor under one database commit."""
    db = SessionLocal()
    try:
        job = None
        if job_id:
            job = (
                db.query(MatchJob).filter(MatchJob.id == job_id, MatchJob.game_id == game_id).with_for_update().first()
            )
            if worker_id and (
                not job
                or job.worker_id != worker_id
                or job.status != "running"
                or not job.lease_expires_at
                or _comparable_utc(job.lease_expires_at) <= _now()
            ):
                raise RuntimeError("Checkpoint lease no longer owned")
        snapshot = db.query(GameSnapshot).filter(GameSnapshot.game_id == game_id, GameSnapshot.seq == seq).first()
        if snapshot is None:
            snapshot = GameSnapshot(game_id=game_id, seq=seq)
            db.add(snapshot)
        snapshot.day = day
        snapshot.phase = phase
        snapshot.truth_state = truth
        snapshot.public_state = public

        checkpoint = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == game_id).first()
        if checkpoint is None:
            checkpoint = MatchCheckpoint(game_id=game_id)
            db.add(checkpoint)
        checkpoint.job_id = job_id
        checkpoint.seq = int(seq)
        checkpoint.day = int(day)
        checkpoint.phase = str(phase)
        checkpoint.status = "running"
        checkpoint.truth_state = _clean(truth)
        checkpoint.public_state = _clean(public)
        checkpoint.cursor = _clean(cursor or {})
        if job is not None:
            job.checkpoint_seq = int(seq)
        db.commit()
    finally:
        db.close()


def save_match_checkpoint(
    game_id: str,
    *,
    job_id: str | None,
    seq: int,
    day: int,
    phase: str,
    truth: dict,
    public: dict,
    status: str = "running",
    cursor: dict[str, Any] | None = None,
) -> None:
    """Upsert the last confirmed execution state for a match."""
    db = SessionLocal()
    try:
        checkpoint = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == game_id).first()
        if checkpoint is None:
            checkpoint = MatchCheckpoint(game_id=game_id)
            db.add(checkpoint)
        checkpoint.job_id = job_id
        checkpoint.seq = int(seq)
        checkpoint.day = int(day)
        checkpoint.phase = str(phase)
        checkpoint.status = str(status)
        checkpoint.truth_state = _clean(truth)
        checkpoint.public_state = _clean(public)
        checkpoint.cursor = _clean(cursor or {})
        if job_id:
            job = db.query(MatchJob).filter(MatchJob.id == job_id).first()
            if job is not None:
                job.checkpoint_seq = int(seq)
        db.commit()
    finally:
        db.close()


def get_match_checkpoint(game_id: str) -> dict[str, Any] | None:
    """Return the latest durable cursor used by recovery tooling."""
    with SessionLocal() as db:
        row = db.query(MatchCheckpoint).filter(MatchCheckpoint.game_id == game_id).first()
        if row is None:
            return None
        return {
            "game_id": row.game_id,
            "job_id": row.job_id,
            "seq": row.seq,
            "day": row.day,
            "phase": row.phase,
            "status": row.status,
            "truth_state": dict(row.truth_state or {}),
            "public_state": dict(row.public_state or {}),
            "cursor": dict(row.cursor or {}),
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


def _decision_audit(row: AgentDecision) -> DecisionAudit:
    return DecisionAudit(
        id=row.id,
        game_id=row.game_id,
        player_id=row.player_id,
        day=int(row.day or 0),
        phase=row.phase or "",
        request=row.phase or "",
        observation=dict(row.observation or {}),
        legal_actions=list(row.legal_actions or []),
        prompt_version=row.prompt_version,
        raw_output=row.raw_output,
        parsed_action=dict(row.parsed_action or {}),
        is_valid=bool(row.is_valid),
        error_type=row.error_type,
        latency_ms=row.latency_ms,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        created_at=row.created_at.timestamp() if row.created_at else 0.0,
        visible_facts=list(row.visible_facts or []),
        candidate_actions=list(row.candidate_actions or []),
        confidence=row.confidence,
        prompt_hash=row.prompt_hash,
        cost_usd=row.cost_usd,
        model_name=row.model_name,
        provider=row.provider,
        metadata=dict(row.decision_metadata or {}),
    )


def checkpoint_decisions(game_id: str, cursor: dict[str, Any]) -> list[DecisionAudit]:
    """Recover just the committed prefix, not later rows waiting for idempotent replay."""
    ids = cursor.get("decision_ids")
    count = int(cursor.get("decision_count") or 0)
    if not count:
        return []
    with SessionLocal() as db:
        query = db.query(AgentDecision).filter_by(game_id=game_id)
        if ids is None:
            # Old checkpoints used a count only. Rows are persisted before advancing the cursor.
            legacy = query.order_by(AgentDecision.created_at, AgentDecision.id).limit(count)
            return [_decision_audit(row) for row in legacy]
        by_id = {row.id: row for row in query.filter(AgentDecision.id.in_(ids))}
        if len(by_id) != count or len(ids) != count:
            raise RuntimeError("Checkpoint decision history is incomplete")
        return [_decision_audit(by_id[identifier]) for identifier in ids]


def recovery_decisions(game_id: str) -> dict[str, list[DecisionAudit]]:
    """Include durable decisions newer than the cursor so a retry can finish an interrupted phase."""
    with SessionLocal() as db:
        by_request = {}
        for row in db.query(AgentDecision).filter_by(game_id=game_id).order_by(AgentDecision.created_at):
            if row.request_id:
                by_request.setdefault(row.request_id, []).append(_decision_audit(row))
        return by_request


def _persist_finished_game(db, state: GameState) -> Game | None:
    """Write authoritative final facts using the caller's transaction."""
    game = db.query(Game).filter(Game.id == state.id).first()
    if game is None:
        return None
    game.status = "finished"
    game.winner = state.winner.value if state.winner else None
    game.current_day = state.day
    game.current_phase = state.phase.value
    game.finished_at = _now()

    for player_state in state.players:
        player = db.query(Player).filter(Player.id == player_state.id).first()
        if player:
            player.is_alive = player_state.alive
            player.death_day = player_state.death_day
            player.death_reason = player_state.death_reason

    # Idempotent bulk-save of events: clear and re-insert at the terminal boundary.
    db.query(GameEvent).filter(GameEvent.game_id == state.id).delete()
    for index, event in enumerate(state.events, start=1):
        seq = event.seq or index
        payload = _clean(event.payload) if isinstance(event.payload, dict) else {}
        phase = event.phase.value if hasattr(event.phase, "value") else str(event.phase)
        event_type = event.type.value if hasattr(event.type, "value") else str(event.type)
        db.add(
            GameEvent(
                id=event.id,
                game_id=state.id,
                seq=seq,
                ts=float(event.ts or 0.0),
                day=event.day,
                phase=phase,
                event_type=event_type,
                actor_id=payload.get("actor_id") or payload.get("voter_id") or payload.get("hunter_id"),
                target_id=payload.get("target_id") or (payload.get("target") or {}).get("id")
                if isinstance(payload.get("target"), dict)
                else payload.get("target_id"),
                visibility=event.visibility,
                content=payload,
            )
        )

    db.query(AgentDecision).filter(AgentDecision.game_id == state.id).delete()
    for record in state.decision_records:
        db.add(
            AgentDecision(
                id=record.id,
                request_id=(getattr(record, "metadata", None) or {}).get("harness_request_id"),
                game_id=state.id,
                player_id=record.player_id,
                day=record.day,
                phase=str(record.phase),
                observation=_clean(record.observation) if isinstance(record.observation, dict) else {},
                legal_actions=list(record.legal_actions or []),
                prompt_version=record.prompt_version or "v1",
                raw_output=_clean(record.raw_output or ""),
                parsed_action=_clean(record.parsed_action) if isinstance(record.parsed_action, dict) else {},
                is_valid=bool(record.is_valid),
                error_type=record.error_type,
                latency_ms=record.latency_ms,
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                candidate_actions=_clean(getattr(record, "candidate_actions", None) or []),
                visible_facts=_clean(getattr(record, "visible_facts", None) or []),
                confidence=getattr(record, "confidence", None),
                prompt_hash=getattr(record, "prompt_hash", None),
                cost_usd=getattr(record, "cost_usd", None),
                model_name=getattr(record, "model_name", None),
                provider=getattr(record, "provider", None),
                decision_metadata=_clean(getattr(record, "metadata", None) or {}),
            )
        )

    db.query(Vote).filter(Vote.game_id == state.id).delete()
    for day, voted in state.vote_history.items():
        for voter_id, target_id in voted.items():
            db.add(Vote(game_id=state.id, day=int(day), voter_id=voter_id, target_id=target_id))

    # Keep the ordered snapshot history and upsert the final authoritative state.
    try:
        truth = _clean(state.snapshot(show_private=True))
        public = _clean(state.snapshot(show_private=False))
        final_seq = int(truth.get("seq") or len(state.events))
        snapshot = (
            db.query(GameSnapshot).filter(GameSnapshot.game_id == state.id, GameSnapshot.seq == final_seq).first()
        )
        if snapshot is None:
            snapshot = GameSnapshot(game_id=state.id, seq=final_seq)
            db.add(snapshot)
        snapshot.day = state.day
        snapshot.phase = state.phase.value
        snapshot.truth_state = truth
        snapshot.public_state = public
    except Exception:
        pass
    return game
