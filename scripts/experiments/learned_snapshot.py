"""Build an offline advice-v2 candidate from frozen SQLite histories without publishing it."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import create_engine
from sqlalchemy.orm import Session


class _Source(NamedTuple):
    lineup: str
    models: list[tuple[str, str]]
    status: str
    review: str
    publish_allowed: bool
    job: str
    learning: str


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _general_lessons(db, roles, players):
    """Check restrictions before grouping. A restricted source must never inherit another source's labels."""
    from backend.db.models import StrategyKnowledgeDoc as Doc
    from backend.domains.werewolf.lessons import AUDIT_ONLY
    from backend.domains.werewolf.lessons import allowed_advice

    docs = db.query(Doc).filter(
        Doc.role.in_(roles),
        Doc.doc_type == "per_step_lesson",
        Doc.doc_version == "advice-v2",
        Doc.status.in_(("candidate", "active")),
        Doc.deidentified.is_(True),
        Doc.contains_current_game_private_info.is_(False),
        Doc.visibility_scope.in_(("public", "global_deidentified")),
        Doc.experiment_id.is_(None),
        Doc.persona_scope.is_(None),
        # Keep the storage floor. Filtering at the promotion threshold here would inflate merged quality.
        Doc.quality_score.between(0.70, 1.0),
    )
    for doc in docs:
        ids, refs = doc.source_report_ids, doc.source_item_ids
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(mid, str) and mid for mid in ids)
            or not isinstance(refs, list)
            or not refs
            or not all(isinstance(step, str) and step for step in refs)
            or not allowed_advice(doc.phase, doc.role, doc.recommended_action)
            or AUDIT_ONLY in (doc.tags or [])
            or doc.contradiction_count
            or doc.human_verdict in {"rejected", "revised"}
            or doc.allowed_roles
            or doc.required_public_facts
            or doc.forbidden_public_facts
            or doc.required_private_state
            or doc.applicability_role not in (None, "", doc.role)
            or doc.applicability_phase not in (None, "", doc.phase)
            or (doc.min_players and players < doc.min_players)
            or (doc.max_players and players > doc.max_players)
        ):
            continue
        yield (doc.role, doc.phase, doc.recommended_action), set(ids), set(refs), doc.quality_score


def _read_history(db, roles, players):
    """Verify the source games, then join each lesson to the decisions that produced it."""
    from backend.db.models import AgentDecision as Decision
    from backend.db.models import Game
    from backend.db.models import Player
    from backend.db.models import PublishedReview
    from backend.db.models import TrackCPostGameJob as Job
    from backend.eval.evolution import standard_training_lineup
    from backend.eval.provenance import MODEL_RUNTIMES
    from backend.eval.provenance import intervention_reason
    from backend.eval.provenance import model_decision
    from backend.infrastructure.persistence.knowledge import eligible_learning_sources

    known = {mid for (mid,) in db.query(Game.id)}
    pending = list(_general_lessons(db, roles, players))
    approved = eligible_learning_sources(db, {mid for _, ids, _, _ in pending for mid in ids})
    rosters, models = defaultdict(dict), defaultdict(set)
    invalid, steps = set(), {}
    players_query = db.query(Player.game_id, Player.id, Player.seat_no, Player.role, Player.is_ai, Player.agent_type)
    for mid, pid, seat, role, ai, runtime in players_query.filter(Player.game_id.in_(approved)):
        if not ai or runtime not in MODEL_RUNTIMES:
            invalid.add(mid)
        rosters[mid][pid] = (seat, role)
    decisions = db.query(
        Decision.game_id,
        Decision.id,
        Decision.player_id,
        Decision.phase,
        Decision.provider,
        Decision.model_name,
        Decision.is_valid,
        Decision.decision_metadata,
    )
    for mid, step, pid, phase, provider, model, valid, meta in decisions.filter(Decision.game_id.in_(approved)):
        if (
            pid not in rosters[mid]
            or not valid
            or not model_decision(provider, meta or {})
            or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", model or "")
        ):
            invalid.add(mid)
            continue
        models[mid].add((provider, model))
        if not intervention_reason(meta or {}):
            steps[step] = (mid, rosters[mid][pid][1], phase)

    games = {}
    gates = (
        db.query(
            Game.id,
            Game.status,
            PublishedReview.status,
            PublishedReview.publish_allowed,
            Job.status,
            Job.extra_metadata,
        )
        .join(PublishedReview, PublishedReview.game_id == Game.id)
        .join(Job, Job.game_id == Game.id)
        .filter(Game.id.in_(approved - invalid))
    )
    for mid, status, review, allowed, job, meta in gates:
        if models[mid] and standard_training_lineup(list(rosters[mid].values())):
            games[mid] = _Source(
                _digest(sorted(rosters[mid].values())),
                sorted(models[mid]),
                status,
                review,
                allowed,
                job,
                meta["learning_status"],
            )

    lessons = []
    for key, ids, refs, score in pending:
        if not ids.issubset(games) or any(step not in steps or steps[step][1:] != key[:2] for step in refs):
            continue
        if {steps[step][0] for step in refs} == ids:
            lessons.append((key, ids, score, _digest(sorted(refs))))
    return known, games, lessons


def _recall(games, groups, roles, players):
    """Re-run the production promotion and match-claim gates on an ephemeral projection."""
    from backend.application.matches.recall import snapshot_advice
    from backend.db.models import AgentDecision
    from backend.db.models import Base
    from backend.db.models import Game
    from backend.db.models import PublishedReview
    from backend.db.models import StrategyKnowledgeDoc as Doc
    from backend.db.models import TrackCPostGameJob as Job
    from backend.infrastructure.persistence.knowledge import promote_advice

    engine = create_engine("sqlite://", hide_parameters=True)
    try:
        Base.metadata.create_all(
            engine, tables=[cls.__table__ for cls in (Game, PublishedReview, Job, AgentDecision, Doc)]
        )
        with Session(engine) as db:
            for mid, source in games.items():
                db.add(Game(id=mid, status=source.status))
                db.add(PublishedReview(game_id=mid, status=source.review, publish_allowed=source.publish_allowed))
                db.add(Job(game_id=mid, status=source.job, extra_metadata={"learning_status": source.learning}))
                # Promotion reads distinct providers only. Keep one anonymous row per observed provider/model.
                for provider, model in source.models:
                    db.add(AgentDecision(game_id=mid, player_id="anonymous", provider=provider, model_name=model))
            for key, sources in sorted(groups.items()):
                role, phase, action = key
                db.add(
                    Doc(
                        id=_digest(key),
                        role=role,
                        phase=phase,
                        doc_type="per_step_lesson",
                        doc_version="advice-v2",
                        recommended_action=action,
                        source_report_ids=sorted(sources),
                        quality_score=round(sum(sources[mid] for mid in sorted(sources)) / len(sources), 4),
                        status="candidate",
                        deidentified=True,
                    )
                )
            db.flush()
            for mid in sorted(games):
                promote_advice(db, mid)
            return snapshot_advice(db, "", roles, players)
    finally:
        engine.dispose()


def build_snapshot(paths: list[Path], players: int, *, evaluation_seeds: Iterable[int] = ()) -> tuple[dict, dict]:
    """Return role/phase tips and an anonymous manifest. Each input must be a standalone frozen history."""
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration

    roles = sorted({role.value for role in get_role_configuration(players)})
    games, seen = {}, {}
    groups, traces = defaultdict(dict), defaultdict(set)
    for path in sorted({p.resolve(strict=True) for p in paths}):
        uri = path.as_uri() + "?mode=ro"
        engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), hide_parameters=True)
        try:
            with Session(engine) as db:
                db.connection().exec_driver_sql("BEGIN")
                known, approved, lessons = _read_history(db, roles, players)
        finally:
            engine.dispose()
        # Reject conflicting copies of the same game instead of pooling stale or revoked evidence.
        signatures = {mid: [] for mid in known}
        for key, ids, quality, trace in lessons:
            traces[key].add(trace)
            for mid in ids:
                signatures[mid].append((key, quality, trace))
                groups[key][mid] = min(groups[key].get(mid, quality), quality)
        for mid in known:
            stamp = _digest((approved.get(mid), sorted(signatures[mid])))
            if seen.setdefault(mid, stamp) != stamp:
                raise ValueError("conflicting histories for the same game")
        games.update(approved)

    # Older records have no seed. Re-running a fixed deck may add games but cannot replace another lineup.
    diverse = {
        key: scores
        for key, scores in groups.items()
        if len({games[mid].lineup for mid, score in scores.items() if score >= 0.75}) >= 2
    }
    tips = _recall(games, diverse, roles, players) if diverse else {}
    evidence = [
        (key, scores, sorted(traces[key]))
        for key, scores in sorted(diverse.items())
        if key[2] in tips.get(key[0], {}).get(key[1], [])
    ]
    used = {mid: games[mid] for _, scores, _ in evidence for mid in scores}
    # Older sources may not carry seeds. Compare actual seat/role allocations.
    training = {g.lineup for g in used.values()}
    held_out = set()
    for seed in evaluation_seeds:
        roster = build_players(get_role_configuration(players), seed=seed)
        lineup = _digest(sorted((p.seat, p.role.value) for p in roster))
        if lineup in training:
            raise ValueError(f"Evaluation seed {seed} repeats a training lineup")
        if lineup in held_out:
            raise ValueError(f"Evaluation seed {seed} has a duplicate evaluation lineup")
        held_out.add(lineup)
    return tips, {
        "held_out_lineups": len(held_out),
        "source_games": len(used),
        "source_lineups": len(training),
        "source_models": sorted({model for g in used.values() for _, model in g.models}),
        "source_fingerprint": _digest((used, evidence)),
        "tips": len(evidence),
    }
