from __future__ import annotations

from collections import Counter
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field
from math import ceil
from typing import Any
from urllib.parse import quote

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentDecision
from backend.db.models import Game
from backend.db.models import KnowledgeUsageFeedback
from backend.db.models import Player
from backend.db.models import StrategyKnowledgeDoc
from backend.eval.provenance import MODEL_RUNTIMES
from backend.eval.provenance import decision_source
from backend.eval.provenance import intervention_reason
from backend.infrastructure.persistence.common import _WOLF_ROLES
from backend.infrastructure.persistence.common import _clean


@dataclass
class _Seat:
    decisions: int = 0
    interventions: int = 0
    sources: set[str] = field(default_factory=set)
    versions: set[str] = field(default_factory=set)
    models: set[str] = field(default_factory=set)


_FALLBACK = ("fallback_used", "fallback", "safe_degradation_used")
_REPAIR = (
    "repair_used",
    "speech_rewritten",
    "speech_repetition_repaired",
    "speech_reply_repaired",
    "speech_vote_repaired",
)


@dataclass
class _DiagnosticSeat:
    dimensions: tuple[str, ...] = ()
    decisions: int = 0
    counts: Counter = field(default_factory=Counter)
    observed: Counter = field(default_factory=Counter)
    # Multiple actions (for example, save and poison) can share a single model response.
    requests: dict[str | int, tuple[int | None, int | None]] = field(default_factory=dict)

    def add(self, dimensions, valid, source, meta, request_id, prompt, completion, latency):
        if not self.dimensions:
            self.dimensions = dimensions
        elif dimensions != self.dimensions:
            self.dimensions = tuple(a if a == b else "mixed" for a, b in zip(self.dimensions, dimensions, strict=True))
        self.decisions += 1
        flags = {
            "invalid": None if valid is None else not valid,
            "fallback": True if source == "fallback" else _any_flag(meta, _FALLBACK),
            "repair": _any_flag(meta, _REPAIR),
        }
        for name, value in flags.items():
            if value is not None:
                self.observed[name] += 1
                self.counts[name] += int(value)
        tokens = prompt + completion if _measured(prompt) and _measured(completion) else None
        key = request_id or self.decisions
        old_tokens, old_latency = self.requests.get(key, (None, None))
        self.requests[key] = (
            _merge_measurement(old_tokens, tokens),
            _merge_measurement(old_latency, latency),
        )


def _measured(value):
    return type(value) is int and value >= 0


def _merge_measurement(old, value):
    # -1 is an internal, sticky conflict. Missing measurements cannot erase evidence.
    if not _measured(value):
        return old
    return value if old is None or old == value else -1


def _any_flag(meta, keys):
    values = [meta[k] for k in keys if isinstance(meta[k], bool)]
    return any(values) if values else None


def _distribution(values, requests):
    ordered = sorted(x for x in values if x is not None)
    n = len(ordered)
    return {
        "observed": n,
        "coverage": round(n / requests, 4),
        "p50": ordered[ceil(n * 0.5) - 1] if n else None,
        "p95": ordered[ceil(n * 0.95) - 1] if n else None,
    }


def _diagnostics(winners, packs, players, evidence):
    sizes = Counter(p.game_id for p in players)
    groups = defaultdict(list)
    for p in players:
        seat = evidence.get((p.game_id, p.id))
        if seat is None or not p.is_ai or (p.agent_type or "").lower() not in MODEL_RUNTIMES:
            continue
        key = (*seat.dimensions, packs[p.game_id] or "unknown", sizes[p.game_id])
        groups[key].append((p.game_id, "wolf" if p.role in _WOLF_ROLES else "village", seat))

    result = []
    for (model, provider, strategy, prompt, pack, size), rows in sorted(groups.items()):
        counts, observed = Counter(), Counter()
        tokens, latencies = [], []
        for _, _, seat in rows:
            counts.update(seat.counts)
            observed.update(seat.observed)
            for usage, duration in seat.requests.values():
                tokens.append(usage if _measured(usage) else None)
                latencies.append(duration if _measured(duration) else None)
        requests = len(tokens)
        row = {
            "model_name": model,
            "provider": provider,
            "strategy_version": strategy,
            "prompt_version": prompt,
            "rule_pack_id": pack,
            "player_count": size,
            "distinct_games": len({mid for mid, _, _ in rows}),
            "seats": len(rows),
            "decisions": sum(seat.decisions for _, _, seat in rows),
            "requests": requests,
            "tokens": _distribution(tokens, requests),
            "latency_ms": _distribution(latencies, requests),
        }
        row["tokens"]["total"] = sum(v for v in tokens if v is not None) if row["tokens"]["observed"] else None
        for name in ("invalid", "fallback", "repair"):
            n = observed[name]
            row[name] = {
                "observed": n,
                "count": counts[name] if n else None,
                "rate": round(counts[name] / n, 4) if n else None,
            }
        for camp in ("wolf", "village"):
            games = {mid for mid, side, _ in rows if side == camp and winners[mid] in {"wolf", "village"}}
            wins = sum(winners[mid] == camp for mid in games)
            row[camp] = {"games": len(games), "wins": wins, "win_rate": round(wins / len(games), 4) if games else None}
        result.append(row)
    return sorted(result, key=lambda r: (-r["distinct_games"], -r["decisions"]))


def _sample(db, limit_games, llm_only, since_iso, game_ids, *, diagnostics=None):
    query = db.query(Game.id, Game.winner, Game.rule_pack_id).filter(Game.status == "finished")
    if since_iso:
        query = query.filter(Game.finished_at >= since_iso)
    if game_ids is not None:
        query = query.filter(Game.id.in_(game_ids))
    sample = (
        query.order_by(Game.finished_at.desc().nullslast(), Game.created_at.desc(), Game.id).limit(limit_games).all()
    )
    winners = {mid: winner for mid, winner, _ in sample}
    evidence = defaultdict(_DiagnosticSeat)
    if not winners:
        return {}, [], {}
    players = db.query(Player).filter(Player.game_id.in_(winners)).all()
    seats = {(p.game_id, p.id): _Seat() for p in players}
    rejected = set(winners) - {p.game_id for p in players}
    # Stream only attribution fields. Do not materialize prompts or private reasoning.
    fields = (
        "source",
        "model_backed",
        "strategy_version",
        "policy_overridden",
        "fallback_used",
        "fallback",
        "safe_degradation_used",
        "speech_rewritten",
        "speech_repetition_repaired",
        "speech_repetition_detected",
    )
    extra = []
    if diagnostics is not None:
        fields += tuple(k for k in _REPAIR if k not in fields)
        extra = [
            AgentDecision.prompt_version,
            AgentDecision.request_id,
            AgentDecision.prompt_tokens,
            AgentDecision.completion_tokens,
            AgentDecision.latency_ms,
        ]
    columns = [
        AgentDecision.decision_metadata[key].as_string()
        if key in {"source", "strategy_version"}
        else AgentDecision.decision_metadata[key].as_boolean()
        for key in fields
    ]
    rows = db.query(
        AgentDecision.game_id,
        AgentDecision.player_id,
        AgentDecision.provider,
        AgentDecision.model_name,
        AgentDecision.is_valid,
        *columns,
        *extra,
    ).filter(AgentDecision.game_id.in_(winners))
    observed = set()
    for mid, pid, provider, model, valid, *values in rows.yield_per(500):
        seat = seats.get((mid, pid))
        if seat is None:
            rejected.add(mid)
            continue
        observed.add(mid)
        meta = dict(zip(fields, values[: len(fields)], strict=True))
        source = decision_source(provider, meta)
        if (
            diagnostics is not None
            and source in {"model", "fallback"}
            and str(provider or "").strip().lower() not in {"", "human", "heuristic", "fallback", "heuristic_fallback"}
            and str(meta.get("source") or "").strip().lower() not in {"human", "heuristic"}
            and meta["model_backed"] is not False
        ):
            prompt, request_id, input_tokens, output_tokens, latency = values[len(fields) :]
            dimensions = (model or "unknown", provider, str(meta["strategy_version"] or "unknown"), prompt or "unknown")
            evidence[mid, pid].add(dimensions, valid, source, meta, request_id, input_tokens, output_tokens, latency)
        seat.decisions += 1
        seat.interventions += int(not valid or bool(intervention_reason(meta)))
        seat.sources.add(source)
        seat.versions.add(str(meta["strategy_version"] or "unknown"))
        if model:
            seat.models.add(model)
    if diagnostics is not None:
        # Observe real attempts before the all-model filter removes fallback games.
        diagnostics.extend(_diagnostics(winners, {mid: pack for mid, _, pack in sample}, players, evidence))
    if llm_only:
        for player in players:
            seat = seats[player.game_id, player.id]
            early_exit = not player.is_alive and player.death_day == 1 and bool(player.model_name)
            if (
                not player.is_ai
                or (player.agent_type or "").lower() not in MODEL_RUNTIMES
                or bool(seat.sources - {"model"})
                or (not seat.decisions and not early_exit)
            ):
                rejected.add(player.game_id)
        winners = {mid: winner for mid, winner in winners.items() if mid in observed and mid not in rejected}
        players = [p for p in players if p.game_id in winners]
    return winners, players, seats


def _bucket(rows):
    wins = sum(won for _, won, _ in rows)
    decisions = sum(s.decisions for _, _, s in rows)
    interventions = sum(s.interventions for _, _, s in rows)
    return {
        "games": len(rows),  # backward-compatible seat count
        "seats": len(rows),
        "distinct_games": len({mid for mid, _, _ in rows}),
        "wins": wins,
        "win_rate": round(wins / len(rows), 4),
        "decisions": decisions,
        "interventions": interventions,
        "intervention_rate": round(interventions / decisions, 4) if decisions else None,
    }


def get_role_model_leaderboard(
    *,
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: str | None = None,
    game_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Partition seats by actual model and strategy. Distinct games are not seat counts."""
    init_db()
    with SessionLocal() as db:
        diagnostics = []
        winners, players, seats = _sample(db, limit_games, llm_only, since_iso, game_ids, diagnostics=diagnostics)
        grouped = defaultdict(lambda: defaultdict(list))
        unobserved = 0
        for p in players:
            seat = seats[p.game_id, p.id]
            unobserved += int(not seat.decisions)
            model = next(iter(seat.models), p.model_name or "") if len(seat.models) <= 1 else "mixed"
            version = next(iter(seat.versions), "unknown") if len(seat.versions) <= 1 else "mixed"
            winner = winners[p.game_id]
            won = winner == ("wolf" if p.role in _WOLF_ROLES else "village")
            source = next(iter(seat.sources), "unobserved") if len(seat.sources) <= 1 else "mixed"
            if not p.is_ai:
                source = "human"
            grouped[((p.agent_type or "unknown").lower(), model, version, source)][p.role].append(
                (p.game_id, won, seat)
            )

        agents = []
        matrix = {}
        for (runtime, model, version, source), roles in sorted(grouped.items()):
            label = runtime + ("/" + quote(model, safe="/") if model else "")
            if version != "unknown":
                label += "@" + quote(version, safe="")
            if source != "model":
                label += "#" + source
            matrix[label] = {role: _bucket(rows) for role, rows in roles.items()}
            agents.append(
                {
                    "agent_label": label,
                    "agent_type": runtime,
                    "model_name": model,
                    "strategy_version": version,
                    "source": source,
                    "by_role": matrix[label],
                    **_bucket([row for rows in roles.values() for row in rows]),
                }
            )
        agents.sort(key=lambda a: (-a["games"], -a["win_rate"]))
        return _clean(
            {
                "sample": {
                    "games": len(winners),
                    "since_iso": since_iso,
                    "llm_only": llm_only,
                    "unobserved_seats": unobserved,
                    "seats": len(players),
                },
                "agents": agents,
                "matrix": matrix,
                "diagnostics": diagnostics,
            }
        )


def get_strategy_attribution(
    *,
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: str | None = None,
    game_ids: list[str] | None = None,
    top_k: int = 20,
) -> dict[str, Any]:
    """Strategy attribution: which knowledge docs got retrieved during games,
    and what their hit/helpful/unhelpful counts look like from the
    knowledge_usage_feedback table joined with the same game subset used by
    the role/model leaderboard.

    Returns:
      {
        "sample": {"games": N},
        "docs_used_total": int,
        "by_doc": [
          {"doc_id": ..., "role": ..., "phase": ...,
           "usage_count": int, "helpful": int, "unhelpful": int,
           "helpful_ratio": float, "quality_score": float, "status": ...}
        ],
        "by_role_phase": {"<role>:<phase>": int},
      }
    """
    init_db()
    db = SessionLocal()
    try:
        winners, players, _ = _sample(db, limit_games, llm_only, since_iso, game_ids)
        game_id_set = set(winners)
        if not game_id_set:
            return {
                "sample": {"games": 0},
                "docs_used_total": 0,
                "by_doc": [],
                "by_role_phase": {},
            }

        feedback_rows = (
            db.query(KnowledgeUsageFeedback).filter(KnowledgeUsageFeedback.game_id.in_(list(game_id_set))).all()
        )

        player_role_map = {p.id: p.role or "unknown" for p in players}

        usage_by_doc: dict[str, dict[str, Any]] = {}
        by_role_phase: dict[str, int] = {}
        for row in feedback_rows:
            entry = usage_by_doc.setdefault(
                row.knowledge_doc_id,
                {
                    "doc_id": row.knowledge_doc_id,
                    "usage_count": 0,
                    "helpful": 0,
                    "unhelpful": 0,
                },
            )
            entry["usage_count"] += 1
            if row.helpful is True:
                entry["helpful"] += 1
            elif row.helpful is False:
                entry["unhelpful"] += 1
            role_key = player_role_map.get(row.player_id, "unknown")
            phase_key = (row.extra_metadata or {}).get("phase") if isinstance(row.extra_metadata, dict) else "unknown"
            role_phase_key = f"{role_key}:{phase_key or 'unknown'}"
            by_role_phase[role_phase_key] = by_role_phase.get(role_phase_key, 0) + 1

        if usage_by_doc:
            doc_rows = (
                db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.id.in_(list(usage_by_doc.keys()))).all()
            )
            doc_meta = {d.id: d for d in doc_rows}
        else:
            doc_meta = {}

        by_doc: list[dict[str, Any]] = []
        for doc_id, entry in usage_by_doc.items():
            doc_row = doc_meta.get(doc_id)
            usage = int(entry["usage_count"])
            helpful = int(entry["helpful"])
            unhelpful = int(entry["unhelpful"])
            helpful_ratio = round(helpful / usage, 4) if usage else 0.0
            by_doc.append(
                {
                    "doc_id": doc_id,
                    "role": doc_row.role if doc_row else None,
                    "phase": doc_row.phase if doc_row else None,
                    "doc_type": doc_row.doc_type if doc_row else None,
                    "status": doc_row.status if doc_row else None,
                    "quality_score": float(doc_row.quality_score or 0.0) if doc_row else 0.0,
                    "usage_count": usage,
                    "helpful": helpful,
                    "unhelpful": unhelpful,
                    "helpful_ratio": helpful_ratio,
                }
            )
        by_doc.sort(key=lambda r: (-r["usage_count"], -r["helpful_ratio"]))
        by_doc = by_doc[:top_k]

        return _clean(
            {
                "sample": {"games": len(game_id_set)},
                "docs_used_total": len(usage_by_doc),
                "by_doc": by_doc,
                "by_role_phase": by_role_phase,
            }
        )
    finally:
        db.close()


# ---------------------------------------------------------------------------
# DecisionTrace coverage tracking (v2 §G2 / §G10)
# ---------------------------------------------------------------------------
