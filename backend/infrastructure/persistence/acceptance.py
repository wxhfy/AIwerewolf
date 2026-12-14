from __future__ import annotations

from typing import Any

from sqlalchemy import func as sa_func

from backend.db.models import AgentDecision
from backend.db.models import EvolutionTournament
from backend.db.models import Game
from backend.db.models import GameEvent
from backend.db.models import GameSnapshot
from backend.db.models import LeaderboardEntry
from backend.db.models import PublishedReview
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import StrategyPatch
from backend.eval.evolution import KnowledgeDocValidator
from backend.eval.evolution import StrategyKnowledgeDoc as StrategyKnowledgeDocData
from backend.eval.evolution import StrategyKnowledgeStore
from backend.eval.evolution import StrategyRetrievalQuery
from backend.eval.evolution import build_acceptance_step_metric
from backend.eval.evolution import build_bc_acceptance_audit
from backend.infrastructure.persistence.knowledge import _knowledge_row_to_dict

_REVIEW_SIGNAL_SECTIONS = (
    "bad_cases",
    "turning_points",
    "counterfactuals",
    "strategy_suggestions",
    "mvp_results",
)


def _iter_review_items(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    items: list[dict[str, Any]] = []
    for section in _REVIEW_SIGNAL_SECTIONS:
        for item in payload.get(section, []) or []:
            if isinstance(item, dict):
                items.append(item)
    return items


def _decision_is_fallback(decision: AgentDecision) -> bool:
    parsed = decision.parsed_action if isinstance(decision.parsed_action, dict) else {}
    metadata = parsed.get("metadata") if isinstance(parsed.get("metadata"), dict) else {}
    return (
        bool(metadata.get("fallback"))
        or bool(parsed.get("agent_fallback"))
        or str(metadata.get("source", "")) == "fallback"
    )


def _decision_is_llm(decision: AgentDecision) -> bool:
    parsed = decision.parsed_action if isinstance(decision.parsed_action, dict) else {}
    metadata = parsed.get("metadata") if isinstance(parsed.get("metadata"), dict) else {}
    source = str(metadata.get("source", "")).lower()
    if source == "llm" and not _decision_is_fallback(decision):
        return True
    if source == "agent_harness" and bool(metadata.get("model_backed")) and not _decision_is_fallback(decision):
        return True
    if bool(metadata.get("fallback")) or source == "fallback":
        return False
    return bool(decision.prompt_tokens or decision.completion_tokens) and not _decision_is_fallback(decision)


def _knowledge_doc_has_embedding(doc: StrategyKnowledgeDocData) -> bool:
    return bool(doc.embedding) and any(abs(float(value)) > 0 for value in doc.embedding)


def _tournament_result_is_llm(result: dict[str, Any]) -> bool:
    if not isinstance(result, dict):
        return False
    metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    runner_mode = str(metadata.get("runner_mode", "")).lower()
    if runner_mode != "llm":
        return False
    total = int(metadata.get("total_decisions") or metadata.get("decision_count") or 0)
    llm_count = int(metadata.get("llm_decision_count") or 0)
    fallback_count = int(metadata.get("fallback_count") or metadata.get("fallback_decision_count") or 0)
    if total <= 0 or fallback_count != 0:
        return False
    return llm_count / max(total, 1) >= 0.95


def _tournament_is_llm(item: EvolutionTournament) -> bool:
    results = list(item.baseline_results or []) + list(item.candidate_results or [])
    return bool(results) and all(_tournament_result_is_llm(result) for result in results)


def _build_bc_acceptance_audit_from_db(db, *, limit_games: int = 200) -> dict[str, Any]:
    """Quantify each documented B/C stage from persisted artifacts.

    This intentionally reports red/low rates when no data exists. Missing data
    is not a pass; operators should run the LLM pipeline and watch these rates
    move instead of treating an empty table as success.
    """
    finished_games = (
        db.query(Game)
        .filter(Game.status == "finished")
        .order_by(Game.finished_at.desc().nullslast(), Game.created_at.desc())
        .limit(limit_games)
        .all()
    )
    game_ids = [game.id for game in finished_games]
    event_counts: dict[str, int] = {}
    snapshot_counts: dict[str, int] = {}
    decisions: list[AgentDecision] = []
    if game_ids:
        event_counts = {
            str(game_id): int(count)
            for game_id, count in (
                db.query(GameEvent.game_id, sa_func.count(GameEvent.id))
                .filter(GameEvent.game_id.in_(game_ids))
                .group_by(GameEvent.game_id)
                .all()
            )
        }
        snapshot_counts = {
            str(game_id): int(count)
            for game_id, count in (
                db.query(GameSnapshot.game_id, sa_func.count(GameSnapshot.id))
                .filter(GameSnapshot.game_id.in_(game_ids))
                .group_by(GameSnapshot.game_id)
                .all()
            )
        }
        decisions = db.query(AgentDecision).filter(AgentDecision.game_id.in_(game_ids)).all()

    reviews = (
        db.query(PublishedReview)
        .order_by(PublishedReview.published_at.desc().nullslast(), PublishedReview.created_at.desc())
        .limit(limit_games)
        .all()
    )
    review_payloads = [row.report_json or {} for row in reviews]
    review_items = [item for payload in review_payloads for item in _iter_review_items(payload)]
    evidence_items = [item for item in review_items if item.get("evidence_event_ids") or item.get("source_event_ids")]
    approved_reviews = [row for row in reviews if row.publish_allowed]

    docs_total = db.query(StrategyKnowledgeDoc).count()
    docs_with_sources = (
        db.query(StrategyKnowledgeDoc)
        .filter(StrategyKnowledgeDoc.source_report_ids.isnot(None))
        .filter(StrategyKnowledgeDoc.source_report_ids != [])
        .count()
    )
    # Keep the dashboard request bounded even on the shared PG, where the
    # strategy table can exceed 100k rows. Full-vector rebuilds belong in the
    # offline experiment scripts, not in /api/metrics/aggregate.
    knowledge_sample_rows = (
        db.query(StrategyKnowledgeDoc)
        .filter(StrategyKnowledgeDoc.status != "deprecated")
        .order_by(StrategyKnowledgeDoc.updated_at.desc().nullslast(), StrategyKnowledgeDoc.created_at.desc())
        .limit(20)
        .all()
    )
    knowledge_docs = [StrategyKnowledgeDocData(**_knowledge_row_to_dict(row)) for row in knowledge_sample_rows]
    validator = KnowledgeDocValidator()
    sanitized_docs = [doc for doc in knowledge_docs if not validator.validate(doc)]
    embedded_docs = [doc for doc in knowledge_docs if _knowledge_doc_has_embedding(doc)]
    active_docs = knowledge_docs[: min(20, len(knowledge_docs))]
    retrieval_hits = 0
    graph_edge_types: set[str] = set()
    if knowledge_docs:
        store = StrategyKnowledgeStore(knowledge_docs)
        for doc in active_docs:
            lessons = store.retrieve(
                StrategyRetrievalQuery(
                    role=doc.role,
                    phase=doc.phase,
                    observation_summary=doc.situation_pattern,
                    situation_tags=list(doc.tags[:3]),
                    top_k=3,
                )
            )
            if any(item.doc_id == doc.doc_id for item in lessons):
                retrieval_hits += 1
        graph_edge_types = {key.rsplit(":", 1)[-1] for key in store.edges}

    patches = db.query(StrategyPatch).all()
    validated_patches = [
        patch
        for patch in patches
        if (isinstance(patch.validation_result, dict) and patch.validation_result.get("passed") is True)
        or patch.status in {"validated", "applied", "promoted", "rolled_back"}
    ]

    tournaments = db.query(EvolutionTournament).all()
    fixed_seed_tournaments = [
        item
        for item in tournaments
        if len(item.seeds or []) == 20
        and len(item.baseline_results or []) == 20
        and len(item.candidate_results or []) == 20
        and int((item.comparison or {}).get("total_games") or 0) == 20
    ]
    fallback_free_tournaments = [
        item for item in tournaments if int((item.comparison or {}).get("candidate_fallback_count") or 0) == 0
    ]
    llm_tournaments = [item for item in tournaments if _tournament_is_llm(item)]
    decided_tournaments = [
        item
        for item in tournaments
        if item.status in {"promoted", "rolled_back"}
        and isinstance(item.decision, dict)
        and "accepted" in item.decision
    ]
    separated_tournaments = [
        item
        for item in tournaments
        if abs(float((item.comparison or {}).get("target_role_avg_score_delta") or 0.0)) > 0.001
        or abs(
            float((item.comparison or {}).get("candidate_avg_score") or 0.0)
            - float((item.comparison or {}).get("baseline_avg_score") or 0.0)
        )
        > 0.001
    ]

    decision_total = len(decisions)
    fallback_count = sum(1 for decision in decisions if _decision_is_fallback(decision))
    llm_count = sum(1 for decision in decisions if _decision_is_llm(decision))
    valid_count = sum(1 for decision in decisions if decision.is_valid)
    finished_total = len(finished_games)
    review_total = len(reviews)
    item_total = len(review_items)
    patch_total = len(patches)
    tournament_total = len(tournaments)

    metrics = [
        build_acceptance_step_metric(
            track="B",
            step_id="B1",
            name="Replay persisted with events and snapshots",
            numerator=sum(
                1 for game in finished_games if event_counts.get(game.id, 0) > 0 and snapshot_counts.get(game.id, 0) > 0
            ),
            denominator=finished_total,
            threshold=1.0,
            evidence="finished games with GameEvent + GameSnapshot rows",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B2",
            name="Player scoreboard generated",
            numerator=sum(1 for payload in review_payloads if payload.get("scoreboard")),
            denominator=review_total,
            threshold=0.95,
            evidence="PublishedReview.report_json.scoreboard",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B3",
            name="SpeechAct analysis produced",
            numerator=sum(1 for row in reviews if row.speech_acts),
            denominator=review_total,
            threshold=0.90,
            evidence="PublishedReview.speech_acts",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B4",
            name="Suspicion matrix produced",
            numerator=sum(1 for row in reviews if row.suspicion_matrix),
            denominator=review_total,
            threshold=0.90,
            evidence="PublishedReview.suspicion_matrix",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B5",
            name="BadCase or Highlight detected",
            numerator=sum(
                1 for payload in review_payloads if payload.get("bad_cases") or payload.get("turning_points")
            ),
            denominator=review_total,
            threshold=0.70,
            evidence="bad_cases / turning_points sections",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B6",
            name="Evidence coverage on review conclusions",
            numerator=len(evidence_items),
            denominator=item_total,
            threshold=0.90,
            evidence="evidence_event_ids on BadCase/Highlight/Counterfactual/StrategySuggestion/MVP",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B7",
            name="Counterfactual coverage",
            numerator=sum(1 for payload in review_payloads if payload.get("counterfactuals")),
            denominator=review_total,
            threshold=0.60,
            evidence="counterfactuals section",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B8",
            name="ValidAgent publish gate pass rate",
            numerator=len(approved_reviews),
            denominator=review_total,
            threshold=0.85,
            evidence="PublishedReview.publish_allowed",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B9",
            name="Runtime fallback-free decisions",
            numerator=max(decision_total - fallback_count, 0),
            denominator=decision_total,
            threshold=1.0,
            evidence="AgentDecision.parsed_action.metadata.fallback",
            details={"fallback_count": fallback_count},
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B10",
            name="Runtime valid decisions",
            numerator=valid_count,
            denominator=decision_total,
            threshold=1.0,
            evidence="AgentDecision.is_valid",
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B11",
            name="Runtime LLM decision source rate",
            numerator=llm_count,
            denominator=decision_total,
            threshold=0.95,
            evidence="AgentDecision.parsed_action.metadata.source == llm / token usage",
            details={"llm_count": llm_count, "non_llm_count": max(decision_total - llm_count, 0)},
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B12",
            name="Leaderboard data available",
            numerator=1 if review_total > 0 or db.query(LeaderboardEntry).count() > 0 else 0,
            denominator=1,
            threshold=1.0,
            evidence="PublishedReview / LeaderboardEntry rows",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C1",
            name="Approved reports converted to knowledge",
            numerator=docs_with_sources,
            denominator=docs_total,
            threshold=1.0,
            evidence="StrategyKnowledgeDoc.source_report_ids",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C2",
            name="Knowledge docs sanitized",
            numerator=len(sanitized_docs),
            denominator=len(knowledge_docs),
            threshold=1.0,
            evidence="KnowledgeDocValidator bounded latest-doc sample",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C3",
            name="Vector index coverage",
            numerator=len(embedded_docs),
            denominator=len(knowledge_docs),
            threshold=1.0,
            evidence="StrategyKnowledgeStore bounded latest-doc embedding sample",
            details={"retrieval_mode": StrategyKnowledgeStore.retrieval_mode},
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C4",
            name="Role/phase/situation retrieval hit rate",
            numerator=retrieval_hits,
            denominator=len(active_docs),
            threshold=0.90,
            evidence="StrategyKnowledgeStore.retrieve() top-k contains the source doc",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C5",
            name="GraphRAG-lite edge coverage",
            numerator=min(len(graph_edge_types), 5),
            denominator=5,
            threshold=0.80,
            evidence="in-memory StrategyKnowledgeStore.edges relation families",
            details={"edge_types": sorted(graph_edge_types)},
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C6",
            name="StrategyPatch validation pass rate",
            numerator=len(validated_patches),
            denominator=patch_total,
            threshold=0.85,
            evidence="StrategyPatch.validation_result / status",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C7",
            name="Fixed 20-seed A/B completion",
            numerator=len(fixed_seed_tournaments),
            denominator=tournament_total,
            threshold=1.0,
            evidence="EvolutionTournament seeds/results/comparison.total_games",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C8",
            name="A/B fallback-free candidates",
            numerator=len(fallback_free_tournaments),
            denominator=tournament_total,
            threshold=1.0,
            evidence="EvolutionTournament.comparison.candidate_fallback_count",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C9",
            name="A/B LLM runner evidence",
            numerator=len(llm_tournaments),
            denominator=tournament_total,
            threshold=1.0,
            evidence="EvolutionTournament result metadata.runner_mode == llm and llm_decision_count/total_decisions >= 95%",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C10",
            name="Promote/Rollback decision recorded",
            numerator=len(decided_tournaments),
            denominator=tournament_total,
            threshold=1.0,
            evidence="EvolutionTournament.status + decision.accepted",
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C11",
            name="Leaderboard separates candidate from baseline",
            numerator=len(separated_tournaments),
            denominator=tournament_total,
            threshold=0.75,
            evidence="score delta or target-role delta is non-zero",
        ),
    ]
    return build_bc_acceptance_audit(metrics).to_dict()
