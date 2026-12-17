"""Decision evidence shared by replay, scoring and the match sample filters."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

MODEL_RUNTIMES = {"harness", "llm", "cognitive"}
NON_MODEL = {"fake", "mock", "simulated", "heuristic", "human", "fallback", "heuristic_fallback"}


def decision_source(provider: str | None, meta: dict) -> str:
    name = str(provider or "").strip().lower()
    source = str(meta.get("source") or "").strip().lower()
    if {source, name} & {"fake", "mock", "simulated"}:
        return "simulation"
    if {source, name} & {"fallback", "heuristic_fallback"} or any(
        meta.get(k) for k in ("fallback", "fallback_used", "safe_degradation_used")
    ):
        return "fallback"
    if "human" in {source, name}:
        return "human"
    if "heuristic" in {source, name} or meta.get("model_backed") is False:
        return "non_model"
    return "model" if name else "unknown"


def model_decision(provider: str | None, meta: dict) -> bool:
    return decision_source(provider, meta) == "model"


def intervention_reason(meta: dict) -> str:
    for key in (
        "policy_overridden",
        "fallback_used",
        "fallback",
        "safe_degradation_used",
        "speech_rewritten",
        "speech_repetition_repaired",
        "speech_repetition_detected",
    ):
        if meta.get(key):
            return key
    if meta.get("source") == "fallback":
        return "fallback"
    if meta.get("model_backed") is False or meta.get("source") in NON_MODEL:
        return "non_model"
    return ""


def model_player_ids(players, records) -> set[str]:
    """Uninstrumented legacy reports can only use their old runtime classification."""
    audited: dict[str, list[bool]] = defaultdict(list)
    for row in records:
        meta: dict[str, Any] = (
            getattr(row, "metadata", None) or (getattr(row, "parsed_action", {}) or {}).get("metadata") or {}
        )
        audited[row.player_id].append(
            model_decision(getattr(row, "provider", None), meta) and not getattr(row, "fallback_used", False)
        )
    return {
        p.id
        for p in players
        if p.is_ai
        and (p.agent_type or "").lower() in MODEL_RUNTIMES
        and (all(audited[p.id]) if p.id in audited else not records and p.agent_type.lower() != "harness")
    }
