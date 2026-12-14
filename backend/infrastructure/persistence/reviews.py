from __future__ import annotations

from typing import Any

from backend.db.analysis_claim import guard_analysis_write
from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentDecision
from backend.db.models import AgentHarnessEvent
from backend.db.models import Evaluation
from backend.db.models import Game
from backend.db.models import GameSnapshot
from backend.db.models import LeaderboardEntry
from backend.db.models import Player
from backend.db.models import PublishedReview
from backend.db.models import Vote
from backend.engine.models import Alignment
from backend.engine.models import BadgeState
from backend.engine.models import EventType
from backend.engine.models import GameEvent as EngineGameEvent
from backend.engine.models import GameState
from backend.engine.models import NightActions
from backend.engine.models import Phase
from backend.engine.models import Player as EnginePlayer
from backend.engine.models import RoleAbilities
from backend.eval.track_b import generate_published_review_document
from backend.infrastructure.persistence.common import _now
from backend.infrastructure.persistence.match_state import _alignment_for_role
from backend.infrastructure.persistence.match_state import _coerce_role
from backend.infrastructure.persistence.match_state import _decision_audit


def _save_post_game_metrics(db, state: GameState) -> None:
    if db.bind.dialect.name == "postgresql":
        db.connection().exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('werewolf_leaderboard'))")
    db.query(Evaluation).filter(Evaluation.game_id == state.id).delete()
    for metric in _compute_player_metrics(state):
        db.add(Evaluation(**metric))

    affected = {(player.agent_type or "ai", player.role.value) for player in state.players}
    for agent_type, role in affected:
        agent_label = f"{agent_type}+{role}"
        entry = (
            db.query(LeaderboardEntry)
            .filter(LeaderboardEntry.name == agent_label, LeaderboardEntry.role == role)
            .first()
        )
        if entry is None:
            entry = LeaderboardEntry(name=agent_label, role=role)
            db.add(entry)
            db.flush()
        rows = (
            db.query(Game.winner)
            .join(Player, Player.game_id == Game.id)
            .filter(
                Game.status == "finished",
                Player.agent_type == agent_type,
                Player.role == role,
            )
            .all()
        )
        alignment = _alignment_for_role(role).value
        entry.games_played = len(rows)
        entry.wins = sum(1 for (row_winner,) in rows if row_winner == alignment)
        entry.losses = entry.games_played - entry.wins
        entry.win_rate = float(entry.wins) / max(1, entry.games_played)


def trace_gaps(game_id: str, session=None) -> int:
    """Compare individual completed requests with persisted decisions, including duplicates."""
    from collections import Counter
    from contextlib import nullcontext

    with nullcontext(session) if session is not None else SessionLocal() as db:
        events = Counter(
            mid
            for (mid,) in db.query(AgentHarnessEvent.request_id).filter_by(game_id=game_id, event_type="run.completed")
        )
        decisions = Counter(mid for (mid,) in db.query(AgentDecision.request_id).filter_by(game_id=game_id))
        # Historical games without any harness instrumentation are explicitly untraced.
        if not events and not any(decisions):
            return 0
        # One accepted two-potion choice maps to two engine actions. The accepted event
        # is authoritative: duplicate saves or the wrong target must still block learning.
        paired = (
            db.query(AgentHarnessEvent.request_id, AgentHarnessEvent.player_id, AgentHarnessEvent.payload)
            .filter_by(game_id=game_id, event_type="action.accepted")
            .filter(AgentHarnessEvent.payload["action_type"].as_string() == "witch_save_and_poison")
            .all()
        )
        gaps = 0
        for request_id, player_id, payload in paired:
            params = payload.get("parameters") or {}
            expected = Counter(
                [
                    (player_id, "witch_save", params.get("save_target_id")),
                    (player_id, "witch_poison", params.get("poison_target_id")),
                ]
            )
            actual = Counter(
                (actor, (action or {}).get("action_type"), (action or {}).get("target_id"))
                for actor, action in db.query(AgentDecision.player_id, AgentDecision.parsed_action).filter_by(
                    game_id=game_id, request_id=request_id
                )
            )
            gaps += abs(events.pop(request_id, 0) - 1)
            gaps += max(2, decisions.pop(request_id, 0)) - sum((expected & actual).values())
        return gaps + sum(
            max(events[k], decisions[k]) - int(bool(events[k] and decisions[k]))
            for k in events.keys() | decisions.keys()
        )


def save_post_game_artifacts(state: GameState) -> dict[str, Any]:
    """Persist derived metrics and reports owned by the Analysis Worker."""
    init_db()
    db = SessionLocal()
    try:
        guard_analysis_write(db)
        _save_post_game_metrics(db, state)
        db.commit()
    finally:
        db.close()
    return save_published_review(state)


def build_post_game_state_from_db(game_id: str) -> GameState | None:
    """Rebuild the event-rich state consumed by post-game capabilities."""
    init_db()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        if game is None or game.status != "finished":
            return None
        snapshot_row = (
            db.query(GameSnapshot).filter(GameSnapshot.game_id == game_id).order_by(GameSnapshot.seq.desc()).first()
        )
        snapshot = dict(snapshot_row.truth_state or {}) if snapshot_row is not None else {}
        snapshot_players = {
            str(item.get("id") or ""): item
            for item in snapshot.get("players", [])
            if isinstance(item, dict) and item.get("id")
        }
        players = [
            EnginePlayer(
                id=row.id,
                seat=int(row.seat_no or 0),
                name=row.name,
                role=_coerce_role(row.role),
                alignment=_alignment_for_role(row.role),
                alive=bool(row.is_alive),
                is_ai=bool(row.is_ai),
                agent_type=row.agent_type or "llm",
                model_name=row.model_name or "",
                prompt_version=row.prompt_version or "v1",
                persona=dict(snapshot_players.get(row.id, {}).get("persona") or {}),
                death_day=row.death_day,
                death_reason=row.death_reason,
            )
            for row in sorted(game.players, key=lambda item: item.seat_no)
        ]
        winner = None
        if game.winner:
            try:
                winner = Alignment(game.winner)
            except ValueError:
                winner = None

        events: list[EngineGameEvent] = []
        snapshot_events = snapshot.get("events") if isinstance(snapshot.get("events"), list) else []
        if snapshot_events:
            for index, item in enumerate(snapshot_events, start=1):
                if not isinstance(item, dict):
                    continue
                try:
                    phase = Phase(str(item.get("phase") or Phase.SETUP.value))
                    event_type = EventType(str(item.get("type") or EventType.SYSTEM_MESSAGE.value))
                except ValueError:
                    continue
                events.append(
                    EngineGameEvent(
                        id=str(item.get("id") or f"{game_id}-event-{index}"),
                        seq=int(item.get("seq") or index),
                        ts=float(item.get("ts") or 0.0),
                        day=int(item.get("day") or 0),
                        phase=phase,
                        type=event_type,
                        visibility=str(item.get("visibility") or "public"),
                        visible_to=list(item.get("visible_to") or []),
                        payload=dict(item.get("payload") or {}),
                    )
                )
        else:
            for row in sorted(game.events, key=lambda item: item.seq):
                try:
                    phase = Phase(row.phase)
                    event_type = EventType(row.event_type)
                except ValueError:
                    continue
                events.append(
                    EngineGameEvent(
                        id=row.id,
                        seq=int(row.seq or 0),
                        ts=float(row.ts or 0.0),
                        day=int(row.day or 0),
                        phase=phase,
                        type=event_type,
                        visibility=row.visibility or "public",
                        payload=dict(row.content or {}),
                    )
                )

        decisions = [
            _decision_audit(row)
            for row in sorted(game.decisions, key=lambda item: (item.day, item.created_at, item.id))
        ]
        vote_history: dict[int, dict[str, str]] = {}
        for row in db.query(Vote).filter(Vote.game_id == game_id).all():
            vote_history.setdefault(int(row.day or 0), {})[row.voter_id] = row.target_id

        state = GameState(
            id=game.id,
            phase=Phase.GAME_END,
            day=int(game.current_day or 0),
            players=players,
            events=events,
            decision_records=decisions,
            votes=dict(snapshot.get("votes") or {}),
            vote_history=vote_history,
            day_history={int(key): value for key, value in dict(snapshot.get("day_history") or {}).items()},
            daily_summaries={int(key): value for key, value in dict(snapshot.get("daily_summaries") or {}).items()},
            daily_summary_facts={
                int(key): value for key, value in dict(snapshot.get("daily_summary_facts") or {}).items()
            },
            winner=winner,
        )
        badge = dict(snapshot.get("badge") or {})
        state.badge = BadgeState(
            holder_id=badge.get("holder_id"),
            candidates=list(badge.get("candidates") or []),
            signup=dict(badge.get("signup") or {}),
            votes=dict(badge.get("votes") or {}),
            history={int(key): value for key, value in dict(badge.get("history") or {}).items()},
            revote_count=int(badge.get("revote_count") or 0),
        )
        night = dict(snapshot.get("night_actions") or {})
        state.night_actions = NightActions(
            guard_target_id=night.get("guard_target_id"),
            last_guard_target_id=night.get("last_guard_target_id"),
            wolf_votes=dict(night.get("wolf_votes") or {}),
            wolf_target_id=night.get("wolf_target_id"),
            witch_save=bool(night.get("witch_save")),
            witch_poison_target_id=night.get("witch_poison_target_id"),
            seer_target_id=night.get("seer_target_id"),
            seer_result=night.get("seer_result"),
            deaths=list(night.get("deaths") or []),
        )
        abilities = dict(snapshot.get("role_abilities") or {})
        state.abilities = RoleAbilities(
            witch_heal_used=bool(abilities.get("witch_heal_used")),
            witch_poison_used=bool(abilities.get("witch_poison_used")),
            hunter_can_shoot=bool(abilities.get("hunter_can_shoot", True)),
            idiot_revealed=bool(abilities.get("idiot_revealed")),
            white_wolf_king_boom_used=bool(abilities.get("white_wolf_king_boom_used")),
        )
        state.current_speaker_id = snapshot.get("current_speaker_id")
        state.pk_targets = list(snapshot.get("pk_targets") or [])
        state.pk_source = snapshot.get("pk_source")
        state.phase_cursor = dict(snapshot.get("phase_cursor") or {})
        return state
    finally:
        db.close()


def _compute_player_metrics(state: GameState) -> list[dict]:
    """Compute simple per-player KPIs the leaderboard / review surface uses.

    Kept intentionally simple here — Track B's reviewer agent can later add
    deeper qualitative metrics by writing extra `Evaluation` rows.
    """
    metrics: list[dict] = []
    winner = state.winner.value if state.winner else None

    chat_by_actor: dict[str, int] = {}
    for event in state.events:
        if event.type.value == "CHAT_MESSAGE":
            actor = event.payload.get("actor_id")
            if actor:
                chat_by_actor[actor] = chat_by_actor.get(actor, 0) + 1

    for p in state.players:
        survived = p.alive
        won = winner is not None and p.alignment.value == winner
        metrics.append(
            {
                "game_id": state.id,
                "player_id": p.id,
                "metric_name": "win",
                "metric_value": 1.0 if won else 0.0,
                "comment": f"role={p.role.value} alignment={p.alignment.value}",
            }
        )
        metrics.append(
            {
                "game_id": state.id,
                "player_id": p.id,
                "metric_name": "survived",
                "metric_value": 1.0 if survived else 0.0,
                "comment": p.death_reason or "",
            }
        )
        metrics.append(
            {
                "game_id": state.id,
                "player_id": p.id,
                "metric_name": "speech_count",
                "metric_value": float(chat_by_actor.get(p.id, 0)),
                "comment": "",
            }
        )
    return metrics


def save_evaluation(game_id: str, player_id: str, metric_name: str, value: float, comment: str = "") -> None:
    db = SessionLocal()
    try:
        db.add(
            Evaluation(
                game_id=game_id, player_id=player_id, metric_name=metric_name, metric_value=value, comment=comment
            )
        )
        db.commit()
    finally:
        db.close()


def save_published_review(state: GameState) -> dict[str, Any]:
    document = generate_published_review_document(state)
    init_db()
    db = SessionLocal()
    try:
        guard_analysis_write(db)
        row = db.query(PublishedReview).filter(PublishedReview.game_id == state.id).first()
        if row is None:
            row = PublishedReview(game_id=state.id)
            db.add(row)
        row.status = document.status
        row.view_scope = document.view_scope
        row.grade = str(document.validation_result.get("grade") or document.status)
        row.score = float(document.validation_result.get("score") or 0.0)
        row.publish_allowed = bool(document.validation_result.get("publish_allowed"))
        row.report_json = document.review_report
        row.markdown = document.markdown
        row.validation_result = document.validation_result
        row.replay_bundle = document.replay_bundle
        row.speech_acts = document.speech_acts
        row.suspicion_matrix = document.suspicion_matrix
        row.repair_history = document.repair_history
        row.extra_metadata = document.metadata
        row.published_at = _now() if row.publish_allowed else None
        db.commit()
        return document.to_dict()
    finally:
        db.close()
