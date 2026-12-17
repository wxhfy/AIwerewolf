"""Three-Tier Per-Step Decision Scoring — cascade architecture.

Tier 1 (DETERMINISTIC): Domain rubrics for every decision.
Tier 2 (LIGHT LLM):    Single-judge LLM for ambiguous decisions (correctness ∈ [0.3,0.7]).
Tier 3 (HEAVY LLM):    Panel for high-impact ambiguous decisions, requiring two valid votes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from dataclasses import field
from typing import Any


@dataclass
class DecisionScore:
    decision_id: str
    player_id: str
    player_name: str
    role: str
    day: int
    phase: str
    action_type: str
    correctness: float
    reasoning_quality: float
    timeliness: float
    impact: float
    overall_score: float = 0.0
    evidence: list[str] = field(default_factory=list)
    alternative: str = ""
    # Three-tier cascade
    needs_light_llm: bool = False
    needs_heavy_llm: bool = False
    light_llm_score: float | None = None
    heavy_llm_score: float | None = None
    scoring_tier: str = "deterministic"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScoredStep:
    """A single scored decision step — bridges PerStepScorer → KnowledgeAbstractor."""

    step_id: str = ""
    step_type: str = ""  # "speech" | "vote" | "night_action"
    day: int = 0
    phase: str = ""
    role: str = ""
    step_score: float = 0.0  # 0-1 overall score from PerStepScorer
    scoring_tier: str = "deterministic"
    action_summary: str = ""  # What the agent did
    is_highlight: bool = False  # score >= 0.75
    is_mistake: bool = False  # score <= 0.30
    mistake_type: str = ""  # "fabrication" | "empty_speech" | "wrong_vote" | "missed_skill" | "bad_target"
    strategy_applied: bool = False
    strategy_impact: float = 0.0
    retrieved_strategies: list[dict] = field(default_factory=list)
    lesson_abstract: str = ""  # Extracted lesson text
    lesson_tags: list[str] = field(default_factory=list)
    evidence_event_ids: list[str] = field(default_factory=list)
    quality_signals: dict[str, Any] = field(default_factory=dict)
    loaded_skills: list[str] = field(default_factory=list)


@dataclass
class PlayerReviewReport:
    """Per-player review report — bridges PerStepScorer → KnowledgeAbstractor."""

    game_id: str = ""
    player_id: str = ""
    role: str = ""
    persona_style: str = ""
    persona_mbti: str = ""
    scored_steps: list[ScoredStep] = field(default_factory=list)


class PerStepScorer:
    """Three-tier decision scorer with cascade architecture.

    Usage:
        scorer = PerStepScorer(llm_client=client)  # client optional
        scores = scorer.score_all(decisions, state_dict, speech_acts)
        # scores now have scoring_tier ∈ {"deterministic","light_llm","heavy_llm"}
    """

    def __init__(self, llm_client: Any = None):
        self._llm = llm_client

    # ---- Tier 1: Deterministic Scoring ----

    def score_vote(self, decision: dict, state: dict) -> DecisionScore:
        tid = decision.get("target_id", "")
        t_align = _align(state, tid)
        t_role = _role(state, tid)
        day = decision.get("day", 0)
        actor_align = _align(state, decision.get("player_id"))
        election = decision.get("phase") == "DAY_BADGE_ELECTION"
        # Faction outcome is only one signal. A tactical bus/bluff may still be reasonable.
        if actor_align not in {"village", "wolf"} or t_align not in {"village", "wolf"}:
            correct = 0.50
        elif election:
            correct = 0.80 if t_align == actor_align else 0.35
        elif actor_align == "wolf":
            correct = 0.90 if t_align == "village" else 0.35
        else:
            correct = 0.95 if t_align == "wolf" else (0.15 if t_role in _KEY_VILLAGE else 0.35)
        overall = round(
            0.50 * correct
            + 0.25 * _reasoning(decision.get("raw_text", ""))
            + 0.10 * min(0.9, 0.5 + day * 0.08)
            + 0.15 * _vote_weight(decision) * 0.6,
            3,
        )
        return DecisionScore(
            decision_id=decision.get("id", ""),
            player_id=decision.get("player_id", ""),
            player_name=decision.get("player_name", ""),
            role=decision.get("player_role", ""),
            day=day,
            phase=decision.get("phase", "DAY_VOTE"),
            action_type="vote",
            correctness=correct,
            reasoning_quality=_reasoning(decision.get("raw_text", "")),
            timeliness=min(0.9, 0.5 + day * 0.08),
            impact=_vote_weight(decision) * 0.6,
            overall_score=overall,
            needs_light_llm=(0.20 < correct < 0.80),
            evidence=[f"{'Election' if election else 'Exile'}: {actor_align} → {t_role} ({t_align})"],
            scoring_tier="deterministic",
        )

    def score_talk(self, decision: dict, speech_acts: list[dict], state: dict) -> DecisionScore:
        from backend.eval.dialogue_quality import score_public_dialogue

        pid = decision.get("player_id", "")
        day = decision.get("day", 0)
        act = next((a for a in speech_acts if a.get("decision_id") and a["decision_id"] == decision.get("id")), None)
        if act is None:
            # Compatibility with older traces lacking decision IDs. Never guess between two speeches.
            matches = [
                a
                for a in speech_acts
                if not a.get("decision_id")
                and a.get("player_id") == pid
                and a.get("day") == day
                and a.get("phase", decision.get("phase")) == decision.get("phase")
            ]
            act = matches[0] if len(matches) == 1 else None
        if act is None:
            dialogue_quality = score_public_dialogue(decision)
            metadata = {"loaded_skills": list((decision.get("metadata") or {}).get("harness_loaded_skills") or [])}
            reasoning_quality = _speech_reasoning(decision.get("raw_text", ""), None)
            overall = 0.45
            if dialogue_quality:
                reasoning_quality = round(0.65 * reasoning_quality + 0.35 * dialogue_quality["score"], 3)
                overall = round(0.45 + 0.35 * (reasoning_quality - 0.5), 3)
                metadata["dialogue_quality"] = dialogue_quality
                metadata["dialogue_quality_adjustment"] = round(0.35 * (reasoning_quality - 0.5), 5)
            return DecisionScore(
                decision_id=decision.get("id", ""),
                player_id=pid,
                player_name=decision.get("player_name", ""),
                role=decision.get("player_role", ""),
                day=day,
                phase=decision.get("phase", "DAY_SPEECH"),
                action_type="talk",
                correctness=0.45,
                reasoning_quality=reasoning_quality,
                timeliness=0.7,
                impact=0.3,
                overall_score=overall,
                needs_light_llm=True,  # No speech act data → definitely needs LLM
                evidence=["Speech not analyzed."],
                metadata=metadata,
                scoring_tier="deterministic",
            )
        metadata = {k: act[k] for k in ("grounded_event_ids", "conflicting_event_ids") if act.get(k)}
        if act.get("conflicting_event_ids"):
            metadata["learning_block_reason"] = "vote_record_conflict"
        elif act.get("unverified_ballot_claim"):
            metadata["learning_block_reason"] = "unverified_ballot_claim"
        elif "private_info_leak_risk" in act.get("risk_flags", []):
            metadata["learning_block_reason"] = "private_info_leak_risk"
        stance = act.get("stance", "neutral")
        risks = len(act.get("risk_flags", [])) * 0.15
        grounded = min(0.2, len(act.get("grounded_event_ids", [])) * 0.1)
        stance_s = {"accuse": 0.8, "defend": 0.8, "claim": 0.7}.get(stance, 0.3)
        correct = max(0.1, min(0.95, stance_s - risks + grounded))
        impact = 0.3 + min(0.3, len(act.get("suspected_players", [])) * 0.05)
        overall = round(
            0.40 * correct + 0.35 * _speech_reasoning(decision.get("raw_text", ""), act) + 0.10 * 0.7 + 0.15 * impact, 3
        )
        dialogue_quality = score_public_dialogue(decision)
        metadata["loaded_skills"] = list((decision.get("metadata") or {}).get("harness_loaded_skills") or [])
        reasoning_quality = _speech_reasoning(decision.get("raw_text", ""), act)
        if dialogue_quality:
            # Keep the standard rubric weights, while making measured turn
            # quality a visible part of the score used by Track C extraction.
            base_reasoning_quality = reasoning_quality
            reasoning_quality = round(0.65 * reasoning_quality + 0.35 * dialogue_quality["score"], 3)
            overall = round(0.40 * correct + 0.35 * reasoning_quality + 0.10 * 0.7 + 0.15 * impact, 3)
            metadata["dialogue_quality"] = dialogue_quality
            metadata["dialogue_quality_adjustment"] = round(0.35 * (reasoning_quality - base_reasoning_quality), 5)
        return DecisionScore(
            decision_id=decision.get("id", ""),
            player_id=pid,
            player_name=decision.get("player_name", ""),
            role=decision.get("player_role", ""),
            day=day,
            phase=decision.get("phase", "DAY_SPEECH"),
            action_type="talk",
            correctness=correct,
            reasoning_quality=reasoning_quality,
            timeliness=0.7,
            impact=impact,
            overall_score=overall,
            needs_light_llm=(0.25 < correct < 0.75),
            evidence=_talk_evidence(act),
            metadata=metadata,
            scoring_tier="deterministic",
        )

    def score_night(self, decision: dict, state: dict) -> DecisionScore:
        at = decision.get("action_type", "")
        tid = decision.get("target_id", "")
        t_role = _role(state, tid)
        t_align = _align(state, tid)
        correct, ev = _night_correct(at, t_role, t_align)
        day = decision.get("day", 0)
        impact = _night_impact(t_role, t_align)
        overall = round(
            0.55 * correct + 0.20 * _reasoning(decision.get("raw_text", "")) + 0.10 * 0.8 + 0.15 * impact, 3
        )
        return DecisionScore(
            decision_id=decision.get("id", ""),
            player_id=decision.get("player_id", ""),
            player_name=decision.get("player_name", ""),
            role=decision.get("player_role", ""),
            day=day,
            phase=decision.get("phase", ""),
            action_type=at,
            correctness=correct,
            reasoning_quality=_reasoning(decision.get("raw_text", "")),
            timeliness=0.8,
            impact=impact,
            overall_score=overall,
            needs_light_llm=(0.25 < correct < 0.75),
            evidence=ev,
            scoring_tier="deterministic",
        )

    def score_other(self, decision: dict) -> DecisionScore:
        """Keep valid lifecycle decisions auditable even without a domain rubric."""
        action_type = str(decision.get("action_type", "") or "unknown")
        reasoning_quality = _reasoning(decision.get("raw_text", ""))
        correctness = 0.5
        timeliness = 0.7
        impact = 0.2
        overall = round(
            0.50 * correctness + 0.25 * reasoning_quality + 0.10 * timeliness + 0.15 * impact,
            3,
        )
        evidence = (
            ["Actor explicitly declined an optional action."]
            if action_type == "skip"
            else ["No specialized deterministic rubric is registered for this lifecycle action."]
        )
        return DecisionScore(
            decision_id=decision.get("id", ""),
            player_id=decision.get("player_id", ""),
            player_name=decision.get("player_name", ""),
            role=decision.get("player_role", ""),
            day=decision.get("day", 0),
            phase=decision.get("phase", ""),
            action_type=action_type,
            correctness=correctness,
            reasoning_quality=reasoning_quality,
            timeliness=timeliness,
            impact=impact,
            overall_score=overall,
            evidence=evidence,
            scoring_tier="deterministic_generic",
            metadata={"generic_rubric": True},
        )

    # ---- Tier 2: Light LLM Scoring ----

    def score_with_light_llm(self, score: DecisionScore, decision: dict, context: dict) -> DecisionScore:
        """Upgrade an ambiguous score with a single lightweight LLM call."""
        if self._llm is None:
            return score
        try:
            from backend.eval.llm_judge import LLMJudgePanel

            panel = LLMJudgePanel(self._llm)
            result = panel.score_step(decision, context)
            if result:
                score.light_llm_score = result.overall / 10.0  # normalize [0,10] → [0,1]
                score.scoring_tier = "light_llm"
                score.evidence.append(
                    f"LLM: reasonability={result.reasonability:.1f} depth={result.reasoning_depth:.1f}"
                )
        except Exception:
            score.metadata["light_llm_unavailable"] = True
        if score.light_llm_score is None:
            score.metadata["light_llm_unavailable"] = True
        return score

    # ---- Tier 3: Heavy LLM Scoring (high-impact only) ----

    def score_with_heavy_llm(self, score: DecisionScore, decision: dict, game_state: dict) -> DecisionScore:
        """Upgrade a high-impact ambiguous score with 3-judge panel.

        Uses per-step evaluation with the full 3-judge + Critic panel
        for decisions that are both ambiguous and high-impact.
        """
        if self._llm is None or not score.needs_heavy_llm:
            return score
        try:
            from backend.eval.llm_judge import LLMJudgePanel

            panel = LLMJudgePanel(self._llm)
            # Use per-step rubric with 3-judge panel (not game-level score_game)
            result = panel.score_step_with_panel(decision, game_state)
            if result:
                score.heavy_llm_score = result.overall / 10.0  # normalize [0,10] → [0,1]
                score.scoring_tier = "heavy_llm"
                score.metadata["judge_agreement"] = getattr(result, "judge_agreement", None)
                votes = result.panel_scores
                score.metadata["panel_votes"] = len(votes)
                # Opposing highlight and mistake judgments are not consensus.
                if votes and min(votes) <= 3 and max(votes) >= 7.5:
                    score.metadata["learning_block_reason"] = "judge_disagreement"
        except Exception:
            score.metadata["heavy_llm_unavailable"] = True
        if score.heavy_llm_score is None:
            score.metadata["heavy_llm_unavailable"] = True
            score.metadata["learning_block_reason"] = "panel_unavailable"
        return score

    # ---- Full Cascade Orchestration ----

    def score_all(
        self,
        decisions: list[dict],
        state: dict,
        speech_acts: list[dict],
        *,
        light_llm: bool = False,
        heavy_llm: bool = False,
    ) -> list[DecisionScore]:
        """Score all decisions with cascade.

        Args:
            decisions: List of decision dicts.
            state: Game state dict with players.
            speech_acts: Speech act analysis results.
            light_llm: If True, run Tier 2 for ambiguous decisions.
            heavy_llm: If True, run Tier 3 for high-impact + ambiguous.

        Returns:
            List of DecisionScore with scoring_tier set.
        """
        scores = []
        for d in decisions:
            phase = str(d.get("phase", ""))
            if (
                d.get("learning_block_reason", "").startswith("unmatched_")
                or d.get("learning_block_reason") == "invalid_vote_weight"
            ):
                s = self.score_other(d)
                s.overall_score = 0.5
                s.impact = 0.0
                s.evidence = ["Missing or inconsistent execution evidence for this decision."]
            elif d.get("action_type") == "skip":
                s = self.score_other(d)
            elif "VOTE" in phase or "BADGE_ELECTION" in phase:
                s = self.score_vote(d, state)
            elif (
                d.get("action_type") in {"talk", "speech"}
                or "SPEECH" in phase
                or "TALK" in phase
                or "LAST_WORDS" in phase
            ):
                s = self.score_talk(d, speech_acts, state)
            elif "NIGHT" in phase or "HUNTER" in phase:
                s = self.score_night(d, state)
            else:
                s = self.score_other(d)
            if d.get("action_type") in {"talk", "speech"}:
                from backend.eval.dialogue_quality import dialogue_learning_block
                from backend.eval.dialogue_quality import score_public_dialogue

                dialogue = s.metadata.get("dialogue_quality")
                prior_metric = score_public_dialogue(d, legacy=True)
                if prior_metric:
                    s.metadata["dialogue_quality_v2"] = prior_metric
                    if not dialogue and prior_metric.get("mode") == "reply":
                        s.metadata["dialogue_learning_block"] = "indirect_mention"
                if dialogue:
                    s.metadata["dialogue_learning_block"] = dialogue_learning_block(d, dialogue) or None
                metadata = d.get("metadata") or {}
                s.metadata["loaded_skills"] = list(metadata.get("harness_loaded_skills") or [])
                s.metadata["fallback_used"] = bool(
                    metadata.get("fallback_used")
                    or metadata.get("fallback")
                    or d.get("learning_block_reason") in {"fallback", "fallback_used"}
                )
            for key in ("vote_weight", "is_pk_vote", "evidence_event_ids", "learning_block_reason", "view_error"):
                if key in d:
                    s.metadata[key] = d[key]
            if s.metadata.get("learning_block_reason"):
                s.needs_light_llm = False
            scores.append(s)

        # Tier 2: Light LLM for ambiguous decisions
        if light_llm and self._llm:
            for s, d in zip(scores, decisions, strict=True):
                if s.needs_light_llm:
                    self.score_with_light_llm(s, d, {"visible_info": _visible_context(d)})

        # Tier 3: Heavy LLM for high-impact + low-confidence + ambiguous
        if heavy_llm and self._llm:
            for s, d in zip(scores, decisions, strict=True):
                if s.needs_light_llm and s.impact > 0.5:
                    s.needs_heavy_llm = True
                    self.score_with_heavy_llm(s, d, {"visible_info": _visible_context(d)})

        # Propagate LLM scores to overall_score so downstream consumers
        # (KnowledgeAbstractor, track_b) use the higher-quality estimate.
        for s in scores:
            if s.scoring_tier == "heavy_llm" and s.heavy_llm_score is not None:
                s.overall_score = s.heavy_llm_score
                adjustment = s.metadata.get("dialogue_quality_adjustment")
                if isinstance(adjustment, (int, float)):
                    s.overall_score = round(max(0.0, min(1.0, s.overall_score + float(adjustment))), 3)
            elif s.scoring_tier == "light_llm" and s.light_llm_score is not None:
                s.overall_score = s.light_llm_score
                adjustment = s.metadata.get("dialogue_quality_adjustment")
                if isinstance(adjustment, (int, float)):
                    s.overall_score = round(max(0.0, min(1.0, s.overall_score + float(adjustment))), 3)

        return scores

    def tally_tiers(self, scores: list[DecisionScore]) -> dict[str, int]:
        """Count decisions per scoring tier."""
        from collections import Counter

        return dict(Counter(s.scoring_tier for s in scores))


# ---- Helpers ----

_KEY_VILLAGE = {"Seer", "Witch", "Hunter", "Guard"}
_WOLF_ROLES = {"Werewolf", "WhiteWolfKing"}


def _role(s, pid):
    for p in s.get("players", []):
        if p.get("id") == pid:
            return p.get("role", "?")
    return "?"


def _align(s, pid):
    for p in s.get("players", []):
        if p.get("id") == pid:
            return p.get("alignment", "?")
    return "?"


def _speech_reasoning(text: str, act: dict | None) -> float:
    """Do not reward padding or a numeric seat over a name."""
    if not text.strip():
        return 0.3
    act = act or {}
    score = 0.5
    if act.get("suspected_players") or act.get("defended_players"):
        score += 0.1
    if any(marker in text for marker in ("因为", "所以", "如果", "但是", "因此", "除非")):
        score += 0.1
    if act.get("grounded_event_ids"):
        score += 0.2
    return score


def _reasoning(text: str) -> float:
    if not text.strip():
        return 0.3
    # Neither length nor an arbitrary seat number is evidence of reasoning.
    s = 0.5
    if any(w in text for w in ["因为", "所以", "如果", "但是", "因此"]):
        s += 0.10
    return min(0.95, s)


def _vote_weight(d):
    return float(d.get("vote_weight", 1.0))


def _talk_evidence(act):
    ev = []
    if act.get("suspected_players"):
        ev.append(f"Accused {len(act['suspected_players'])}")
    if act.get("grounded_event_ids"):
        ev.append(f"Grounded in {len(act['grounded_event_ids'])} events")
    if act.get("risk_flags"):
        ev.append(f"Risks: {','.join(act['risk_flags'])}")
    return ev or ["Neutral speech"]


def _night_correct(at, trole, talign):
    if at == "attack":
        if trole in _KEY_VILLAGE:
            return 0.90, [f"Targeted key role {trole}"]
        return (0.60, ["Attacked villager"]) if talign == "village" else (0.10, [f"Attacked wolf {trole}"])
    if at == "divine":
        return (0.95, [f"Found wolf {trole}"]) if talign == "wolf" else (0.50, ["Checked a villager"])
    if at in ("guard", "guard_protect"):
        return (0.85, [f"Protected {trole}"]) if trole in _KEY_VILLAGE else (0.50, ["Guarded non-key"])
    if at == "witch_save":
        return (
            (0.95, [f"Saved {trole}"])
            if trole in _KEY_VILLAGE
            else (0.10, ["Saved wolf"])
            if talign == "wolf"
            else (0.75, ["Saved villager"])
        )
    if at == "shoot":
        if talign == "wolf":
            return 0.95, ["Hunter identified a wolf"]
        if talign == "village":
            return 0.05 if trole in _KEY_VILLAGE else 0.20, ["Hunter eliminated a villager"]
        return 0.50, ["Unknown hunter target"]
    if at == "witch_poison":
        return (
            (0.95, [f"Poisoned wolf {trole}"])
            if talign == "wolf"
            else (0.05, [f"Poisoned key {trole}"])
            if trole in _KEY_VILLAGE
            else (0.20, ["Poisoned villager"])
        )
    return 0.50, ["Unknown"]


def _night_impact(trole, talign):
    return 0.85 if trole in _KEY_VILLAGE else (0.70 if talign == "wolf" else 0.40)


def _visible_context(decision: dict) -> str:
    """Never serialize a moderator snapshot, role roster or future events into a step prompt."""
    view = decision.get("observation") or {}
    player = decision.get("player_id")
    if not player or view.get("player_id") != player:
        return "没有可核对的当时视角"
    recent = []
    for event in (view.get("public_events") or [])[-8:]:
        if event.get("visibility", "public") != "public":
            continue
        payload = event.get("payload") or {}
        recent.append(
            {
                "type": event.get("type"),
                **{
                    k: str(payload[k])[:120]
                    for k in ("actor_id", "speech", "voter_id", "target_id", "notice")
                    if k in payload
                },
            }
        )
    private = []
    for event in (view.get("private_events") or [])[-4:]:
        if player not in (event.get("visible_to") or []):
            continue
        payload = event.get("payload") or {}
        private.append({k: str(payload[k])[:60] for k in ("kind", "target_id", "is_wolf") if k in payload})
    context = {
        "座位表": [
            [p.get("seat"), str(p.get("id") or "")[:40], str(p.get("name") or "")[:32]] for p in view.get("players", [])
        ],
        "存活座位": [p.get("seat") for p in view.get("players", []) if p.get("alive")],
        "可选目标": [p.get("id") for p in view.get("legal_targets", []) if isinstance(p, dict)],
        "公开记录": recent,
        "本人结果": private,
    }
    # Drop whole old records, never truncate JSON or expose additional fields.
    for group in (recent, private, context["座位表"], context["可选目标"]):
        while group:
            payload = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
            if len(payload) <= 2400:
                return payload
            group.pop(0)
    return "{}"
