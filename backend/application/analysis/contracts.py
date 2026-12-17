from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic import Field


class AnalysisJobView(BaseModel):
    status: str = "not_scheduled"
    attempts: int = 0
    max_attempts: int = 0
    last_error: str = ""
    retry_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class DiscussionPhaseView(BaseModel):
    speech_turns: int
    eligible_turns: int
    evidence_checked: int = 0
    evidence_passed: int = 0
    evidence_rejections: dict[str, int] = Field(default_factory=dict)
    bystander_turns: int = 0
    skill_loads: int
    fallback_turns: int
    scored_turns: int
    challenges: int
    anchored_challenges: int
    replies: int
    direct_replies: int
    position_updates: int
    scoring_coverage: float | None
    mean_dialogue_score: float | None
    mean_challenge_score: float | None
    mean_reply_score: float | None
    mean_topic_overlap: float | None


class VoteChangeView(BaseModel):
    day: int
    seat: int
    original: int
    executed: int
    pk: bool


class ReplyBallotView(BaseModel):
    day: int
    speaker: int
    asker: int
    before: int | None
    after: int | None
    executed: int
    pk: bool


class InteractionView(BaseModel):
    reply_ballots: list[ReplyBallotView] = Field(default_factory=list)
    model_actions: int = 0
    policy_changes: int = 0
    speech_rewrites: int = 0
    reply_repairs: int = 0
    night_choices: int = 0
    proposals_seen: int = 0
    proposal_matches: int = 0
    replies: int = 0
    replies_with_vote: int = 0
    replies_with_stance: int = 0
    votes_matching_stance: int = 0
    vote_changes: list[VoteChangeView] = Field(default_factory=list)


class MatchAnalysisResponse(BaseModel):
    interactions: InteractionView | None = None
    match_id: str
    match_status: str
    job: AnalysisJobView
    decision_count: int = 0
    evaluated_decision_count: int = 0
    evaluation_coverage: float = 0.0
    average_score: float | None = None
    highlight_count: int = 0
    mistake_count: int = 0
    review_status: str | None = None
    evaluator_versions: dict[str, int] = Field(default_factory=dict)
    scoring_tiers: dict[str, int] = Field(default_factory=dict)
    trace_gaps: int = 0
    fallback_count: int = 0
    learning_status: str = "pending"
    learning_block_reason: str | None = None
    strategy_counts: dict[str, int] = Field(default_factory=dict)
    debate_quality: dict[str, float | int] = Field(default_factory=dict)
    debate_phases: dict[str, DiscussionPhaseView] = Field(default_factory=dict)


class DecisionTraceItem(BaseModel):
    id: str
    player_id: str
    day: int
    phase: str
    action_type: str
    is_valid: bool
    error_type: str | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model_name: str | None = None
    provider: str | None = None
    created_at: str | None = None


class DecisionEvaluationItem(BaseModel):
    id: str
    decision_id: str
    player_id: str
    day: int
    phase: str
    action_type: str
    role: str
    correctness: float
    reasoning_quality: float
    timeliness: float
    impact: float
    overall_score: float
    scoring_tier: str
    evidence: list[str] = Field(default_factory=list)
    alternative: str = ""
    is_highlight: bool
    is_mistake: bool
    evaluator_version: str
    evaluator_model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class StrategyKnowledgeItem(BaseModel):
    id: str
    doc_type: str
    role: str
    phase: str
    status: str
    maturity: str
    situation_pattern: str
    recommended_action: str
    avoid_action: str | None = None
    source_count: int = 0
    rationale: str
    quality_score: float
    confidence: float
    confidence_tier: str
    source_game_id: str | None = None
    source_decision_id: str | None = None
    doc_version: str
    created_at: str | None = None


class AnalysisRetryResponse(BaseModel):
    match_id: str
    status: str
    requested_by: str
