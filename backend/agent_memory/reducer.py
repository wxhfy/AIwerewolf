from __future__ import annotations

import math
import re
from dataclasses import asdict
from typing import Any

from backend.agent_harness.contracts import DecisionRequest
from backend.agent_memory.config import CognitiveDynamics
from backend.agent_memory.config import derive_dynamics
from backend.agent_memory.config import load_memory_settings
from backend.agent_memory.models import ActorMemoryState
from backend.agent_memory.models import BeliefState
from backend.agent_memory.models import EpisodicMemory
from backend.agent_memory.models import EvidenceEdge
from backend.agent_memory.models import GoalState
from backend.agent_memory.models import RelationshipState
from backend.agent_memory.models import SpeechClaim
from backend.agent_memory.speech import SpeechInterpreter
from backend.agent_memory.speech import is_seer_report
from backend.domains.werewolf.public_disputes import public_disputes

_WORD_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


class CognitiveMemoryReducer:
    """Deterministically update subjective memory from actor-visible events."""

    def __init__(self) -> None:
        self.settings = load_memory_settings()
        self.speech = SpeechInterpreter()

    def dynamics(self, state: ActorMemoryState, request: DecisionRequest) -> CognitiveDynamics:
        return derive_dynamics(self.settings, request.agent_profile, state.affect)

    def update(self, state: ActorMemoryState, request: DecisionRequest) -> None:
        observation = request.information_state.observation
        day = int(observation.get("day") or request.domain_metadata.get("day") or 0)
        phase = str(observation.get("phase") or request.domain_metadata.get("phase") or "")
        previous_phase = state.last_context_phase
        self._ensure_social_models(state, request)

        by_seq = {}
        for event in request.information_state.visible_history:
            seq = int(event.get("seq") or 0)
            if seq > state.last_event_seq:
                by_seq.setdefault(seq, event)
            elif seq > 0 and self._is_check(event):
                # 旧档只有估计值。只从本人可见的原始查验恢复，不从摘要反推，也不重复触发情绪。
                target = state.beliefs.get(str(event["payload"]["target_id"]))
                if target is not None and not target.private_result:
                    self._remember_check(state, event)
        events = [by_seq[seq] for seq in sorted(by_seq)]
        for event in events:
            self._advance_day(state, request, int(event.get("day") or 0))
            self._apply_event(state, request, event, self.dynamics(state, request))
            state.affect.normalize()
            state.last_event_seq = int(event["seq"])
        self._advance_day(state, request, day)

        self._refresh_goals(state, request)
        self._update_phase_summaries(state, events)
        state.last_delta_event_count = len(events)
        state.last_context_seq = state.last_event_seq
        state.last_context_phase = phase
        state.last_context_day = day
        if events or phase != previous_phase:
            state.version += 1
        dynamics = self.dynamics(state, request)
        self._refresh_working_memory(state, dynamics)
        self._trim_episodes(state)
        evidence_capacity = self.settings.limits.episodic_capacity * 2
        state.claims = state.claims[-evidence_capacity:]
        state.evidence_graph = state.evidence_graph[-evidence_capacity:]
        state.affect.normalize()

    def _advance_day(self, state: ActorMemoryState, request: DecisionRequest, day: int) -> None:
        # 重建和增量处理都按事件日衰减。一次补发多日历史也只对每个跨日间隔生效一次。
        if state.last_day and day > state.last_day:
            self._decay_between_days(state, day - state.last_day, self.dynamics(state, request))
        state.last_day = max(state.last_day, day)

    def _trim_episodes(self, state: ActorMemoryState) -> None:
        capacity = self.settings.limits.episodic_capacity
        if len(state.episodic) <= capacity:
            return
        # 同一目标只保留最后一次亲验，给其余事件留出滚动窗口。
        checks = {b.last_updated_seq for b in state.beliefs.values() if b.private_result in {"wolf", "not_wolf"}}
        overflow = len(state.episodic) - capacity
        retained = []
        for item in state.episodic:
            if overflow and not (item.event_seq in checks and "seer_result" in item.tags):
                overflow -= 1
            else:
                retained.append(item)
        state.episodic = retained[-capacity:]

    def retrieved(self, state: ActorMemoryState, request: DecisionRequest) -> list[EpisodicMemory]:
        query = self._query_terms(request, state)
        memory_bias = str(request.agent_profile.get("persona", {}).get("memory_bias") or "comprehensive")
        current_seq = max(state.last_event_seq, 1)
        dynamics = self.dynamics(state, request)
        weights = dynamics.retrieval_weights

        def score(memory: EpisodicMemory) -> float:
            age = max(0, current_seq - memory.event_seq)
            recency = 1.0 / (1.0 + age / 8.0)
            relevance = self._overlap(query, self._tokens(memory.content + " " + " ".join(memory.tags)))
            unresolved = (
                1.0
                if any(goal.status == "active" and goal.target_player_id in memory.actor_ids for goal in state.goals)
                else 0.0
            )
            emotional = min(1.0, abs(memory.valence))
            if memory_bias == "first_impression":
                recency = max(recency, 1.0 / (1.0 + memory.event_seq / max(1, current_seq)))
            return (
                weights["importance"] * memory.importance
                + weights["relevance"] * relevance
                + weights["recency"] * recency
                + weights["goal"] * unresolved
                + weights["emotion"] * emotional
            )

        ranked = sorted(state.episodic, key=lambda item: (score(item), item.event_seq), reverse=True)
        return ranked[: dynamics.retrieved_episode_limit]

    def prompt_snapshot(
        self,
        state: ActorMemoryState,
        request: DecisionRequest,
        retrieved: list[EpisodicMemory],
    ) -> dict[str, Any]:
        beliefs = sorted(
            state.beliefs.values(),
            key=lambda item: (abs(item.wolf_probability - 0.5) * item.confidence, item.player_id),
            reverse=True,
        )
        relationships = sorted(
            state.relationships.values(),
            key=lambda item: (max(abs(item.trust), item.threat, item.influence), item.player_id),
            reverse=True,
        )
        dynamics = self.dynamics(state, request)
        confirmed_private_facts = [
            {
                "fact_id": item.memory_id,
                "event_seq": item.event_seq,
                "day": item.day,
                "kind": item.kind,
                "summary": item.content,
                "actor_ids": list(item.actor_ids),
                "tags": list(item.tags),
                "certainty": "confirmed",
            }
            for item in state.episodic
            if item.source == "private" and "role_assignment" not in item.tags
        ][-12:]
        for fact in confirmed_private_facts:
            if "seer_result" in fact["tags"] and fact["actor_ids"]:
                target_id = fact["actor_ids"][-1]
                belief = state.beliefs.get(target_id)
                if (
                    belief
                    and belief.last_updated_seq == fact["event_seq"]
                    and belief.private_result in {"wolf", "not_wolf"}
                ):
                    fact.update(target_id=target_id, result=belief.private_result)
        reports = self._public_seer_reports(state, request.information_state.visible_history)
        return {
            "working_memory": list(state.working_memory),
            "beliefs": [asdict(item) for item in beliefs[:8]],
            "relationships": [asdict(item) for item in relationships[:8]],
            "affect": asdict(state.affect),
            "active_goals": [asdict(item) for item in state.goals if item.status == "active"][:4],
            "recent_claims": [asdict(item) for item in state.claims[-12:]],
            "public_seer_reports": reports,
            "public_disputes": public_disputes(request, reports),
            "confirmed_private_facts": confirmed_private_facts,
            "evidence_graph": [asdict(item) for item in state.evidence_graph[-16:]],
            "retrieved_episodes": [asdict(item) for item in retrieved],
            "last_action": dict(state.last_action),
            "public_phase_summaries": list(state.phase_summaries.values())[-6:],
            "context_checkpoint": {
                "schema": state.context_version,
                "memory_version": state.version,
                "visible_seq": state.last_context_seq,
                "phase": state.last_context_phase,
                "day": state.last_context_day,
                "delta_event_count": state.last_delta_event_count,
                "incremental": True,
            },
            "memory_policy": {
                "version": self.settings.version,
                "raw_event_window": dynamics.recent_event_limit,
                "retrieved_episode_limit": dynamics.retrieved_episode_limit,
                "working_memory_limit": dynamics.working_chunk_limit,
                "retrieval_weights": dynamics.retrieval_weights,
                "subjective": True,
            },
            "decision_kind": request.decision_point.kind,
        }

    @staticmethod
    def _public_seer_reports(state: ActorMemoryState, history: tuple = ()) -> list[dict[str, Any]]:
        # Derive from existing attributed claims, never summaries, belief scores or private results.
        reports = {}
        days = {
            item.event_seq: item.day
            for item in state.episodic
            if item.source == "public" and item.kind == "chat_message"
        }
        for claim in state.claims:
            if claim.retracted or not is_seer_report(claim):
                continue
            key = (claim.speaker_id, claim.target_id)
            prior = reports.get(key)
            reports[key] = {
                "speaker_id": claim.speaker_id,
                "target_id": claim.target_id,
                "seq": claim.event_seq,
                "first_seq": prior["first_seq"] if prior else claim.event_seq,
                "first_day": prior["first_day"] if prior else days.get(claim.event_seq),
                "value": claim.value,
                "conflict": claim.contradicted or bool(prior and (prior["conflict"] or prior["value"] != claim.value)),
            }
        # A claim can outlive the episode window. Recover only its date from the
        # original public event, never from a model-generated summary.
        if any(not report["first_day"] for report in reports.values()):
            dates = {
                e["seq"]: e.get("day")
                for e in history
                if e.get("seq") and e.get("visibility") == "public" and e.get("type") == "CHAT_MESSAGE"
            }
            for report in reports.values():
                report["first_day"] = report["first_day"] or dates.get(report["first_seq"])
        # A later correct guess cannot erase a prior public contradiction.
        reviews = {}
        for edge in state.evidence_graph:
            if edge.relation == "report_refuted" or (
                edge.relation == "report_supported" and edge.source_player_id not in reviews
            ):
                reviews[edge.source_player_id] = edge
        for report in reports.values():
            if review := reviews.get(report["speaker_id"]):
                report.update(prior_reveal=review.relation, reveal_seq=review.event_seq)
        return list(reports.values())

    def _review_public_exile(
        self, state: ActorMemoryState, target: str, camp: str, seq: int, dynamics: CognitiveDynamics
    ) -> None:
        for report in self._public_seer_reports(state):
            if report["target_id"] != target or report["conflict"]:
                continue
            speaker = report["speaker_id"]
            if any(
                edge.target_player_id == target
                and edge.source_player_id == speaker
                and edge.relation in {"report_supported", "report_refuted"}
                for edge in state.evidence_graph
            ):
                continue
            matched = report["value"] == camp
            # A correct public check could be a lucky guess. A mismatch is stronger evidence.
            delta = (
                self.settings.dynamics["event_response_scale"] * dynamics.social_sensitivity * (0.5 if matched else -1)
            )
            relation = state.relationships.get(speaker)
            if relation:
                relation.trust += delta
                relation.last_updated_seq = seq
                relation.normalize()
            state.evidence_graph.append(
                EvidenceEdge(
                    edge_id=f"exile:{seq}:{speaker}",
                    event_seq=seq,
                    source_player_id=speaker,
                    target_player_id=target,
                    relation="report_supported" if matched else "report_refuted",
                    weight=0.5 if matched else -1.0,
                    confidence=1.0,
                    evidence_text=f"Public exile revealed {camp} for the target of report #{report['seq']}",
                )
            )

    def _update_phase_summaries(self, state: ActorMemoryState, events: list[dict[str, Any]]) -> None:
        """Build compact public phase summaries from only actor-visible deltas."""
        for event in events:
            if event.get("visibility") != "public":
                continue
            payload = dict(event.get("payload") or {})
            day = int(event.get("day") or 0)
            phase = str(event.get("phase") or "")
            key = f"{day}:{phase}"
            summary = state.phase_summaries.setdefault(
                key,
                {
                    "key": key,
                    "day": day,
                    "phase": phase,
                    "first_seq": int(event.get("seq") or 0),
                    "last_seq": int(event.get("seq") or 0),
                    "event_count": 0,
                    "speeches": [],
                    "votes": [],
                    "deaths": [],
                    "highlights": [],
                },
            )
            seq = int(event.get("seq") or 0)
            summary["first_seq"] = min(int(summary.get("first_seq") or seq), seq)
            summary["last_seq"] = max(int(summary.get("last_seq") or seq), seq)
            summary["event_count"] = int(summary.get("event_count") or 0) + 1
            event_type = str(event.get("type") or "")
            if event_type == "CHAT_MESSAGE":
                speech = str(payload.get("speech") or payload.get("message") or "").strip()
                if speech:
                    speeches = list(summary.get("speeches") or [])
                    speeches.append(
                        {
                            "seq": seq,
                            "speaker_id": str(payload.get("actor_id") or payload.get("speaker_id") or ""),
                            "speaker_name": str(payload.get("actor_name") or payload.get("speaker_name") or ""),
                            "text": speech[:240],
                        }
                    )
                    summary["speeches"] = speeches[-6:]
            elif event_type == "VOTE_CAST":
                votes = list(summary.get("votes") or [])
                votes.append(
                    {
                        "seq": seq,
                        "voter_id": str(payload.get("voter_id") or ""),
                        "vote_weight": payload.get("vote_weight", 1),
                        "is_pk_vote": bool(payload.get("is_pk_vote")),
                        "target_id": str(payload.get("target_id") or ""),
                    }
                )
                # Retain primary and PK votes for the full 12-seat table. The
                # prompt still displays at most eight per phase.
                summary["votes"] = votes[-24:] if phase == "DAY_VOTE" else votes[-8:]
            elif event_type == "PLAYER_DIED":
                deaths = list(summary.get("deaths") or [])
                deaths.append(
                    {
                        "seq": seq,
                        "player_id": str(payload.get("player_id") or ""),
                        "reason": str(payload.get("reason") or ""),
                    }
                )
                summary["deaths"] = deaths[-4:]
            elif event_type in {"GAME_END", "HUNTER_SHOT", "WHITE_WOLF_KING_BOOM"}:
                message = str(payload.get("message") or "").strip()
                if message:
                    highlights = list(summary.get("highlights") or [])
                    highlights.append({"seq": seq, "type": event_type, "text": message[:240]})
                    summary["highlights"] = highlights[-4:]
        if len(state.phase_summaries) > 12:
            retained = sorted(
                state.phase_summaries.values(),
                key=lambda item: (int(item.get("day") or 0), int(item.get("last_seq") or 0)),
            )[-12:]
            state.phase_summaries = {str(item.get("key")): item for item in retained}

    def record_action(self, state: ActorMemoryState, request: DecisionRequest, action: Any) -> None:
        parameters = dict(getattr(action, "parameters", {}) or {})
        response = dict(getattr(action, "response", {}) or {})
        reasoning = str(getattr(action, "reasoning", "") or "")[:500]
        action_type = str(getattr(action, "action_type", ""))
        target_id = str(parameters.get("target_id") or parameters.get("poison_target_id") or "") or None
        state.last_action = {
            "sequence": request.decision_point.sequence,
            "day": request.domain_metadata.get("day"),
            "phase": request.domain_metadata.get("phase"),
            "action_type": action_type,
            "target_id": target_id,
            "response": response,
            "reasoning": reasoning,
        }
        content = f"I chose {action_type}"
        if target_id:
            content += f" targeting {target_id}"
        if reasoning:
            content += f" because {reasoning}"
        state.episodic.append(
            EpisodicMemory(
                memory_id=f"decision:{request.request_id}",
                event_seq=state.last_event_seq,
                day=int(request.domain_metadata.get("day") or 0),
                phase=str(request.domain_metadata.get("phase") or ""),
                kind="self_action",
                content=content[:1000],
                source="self",
                importance=self.settings.event_salience["self_action"],
                confidence=state.affect.confidence,
                actor_ids=[target_id] if target_id else [],
                tags=["self_action", action_type],
            )
        )
        dynamics = self.dynamics(state, request)
        self._refresh_working_memory(state, dynamics)
        self._trim_episodes(state)

    def _ensure_social_models(self, state: ActorMemoryState, request: DecisionRequest) -> None:
        observation = request.information_state.observation
        known_wolves = {str(item.get("id")) for item in observation.get("known_wolves") or []}
        for player in observation.get("players") or []:
            player_id = str(player.get("id") or "")
            if not player_id or player_id == state.actor_id:
                continue
            belief = state.beliefs.setdefault(player_id, BeliefState(player_id=player_id))
            relation = state.relationships.setdefault(player_id, RelationshipState(player_id=player_id))
            if player_id in known_wolves and belief.private_result != "teammate":
                belief.private_result = "teammate"
                belief.wolf_probability = 1.0
                belief.confidence = 1.0
                belief.evidence_for = ["Known teammate from role-private information"]
                relation.trust = max(relation.trust, 0.75)
                relation.closeness = max(relation.closeness, 0.5)
                belief.normalize()
                relation.normalize()

    @staticmethod
    def _is_check(event: dict[str, Any]) -> bool:
        payload = event.get("payload") or {}
        return (
            event.get("visibility") == "private"
            and event.get("type") == "PRIVATE_INFO"
            and payload.get("kind") == "seer_result"
            and bool(payload.get("target_id"))
            and type(payload.get("is_wolf")) is bool
        )

    def _remember_check(self, state: ActorMemoryState, event: dict[str, Any]) -> None:
        payload = event["payload"]
        target_id = str(payload["target_id"])
        belief = state.beliefs.setdefault(target_id, BeliefState(player_id=target_id))
        is_wolf = payload["is_wolf"]
        belief.private_result = "wolf" if is_wolf else "not_wolf"
        bound = "certainty_ceiling" if is_wolf else "certainty_floor"
        belief.wolf_probability = self.settings.dynamics[bound]
        belief.confidence = 1.0
        evidence = (
            f"Private divine result: {payload.get('target_name') or target_id} is {'wolf' if is_wolf else 'not wolf'}"
        )
        bucket = belief.evidence_for if is_wolf else belief.evidence_against
        if evidence not in bucket:
            bucket.append(evidence)
        belief.last_updated_seq = int(event["seq"])
        belief.normalize()

    def _apply_event(
        self,
        state: ActorMemoryState,
        request: DecisionRequest,
        event: dict[str, Any],
        dynamics: CognitiveDynamics,
    ) -> None:
        payload = dict(event.get("payload") or {})
        event_type = str(event.get("type") or "")
        seq = int(event.get("seq") or 0)
        day = int(event.get("day") or 0)
        phase = str(event.get("phase") or "")
        source = "private" if event.get("visibility") == "private" else "public"
        if payload.get("kind") == "seer_result" and not self._is_check(event):
            return
        if event_type in {"VOTE_CAST", "CHAT_MESSAGE"} and event.get("visibility") != "public":
            return
        election = phase == "DAY_BADGE_ELECTION" or payload.get("badge_election")
        content, importance, valence, actor_ids, tags = self._event_memory(event_type, payload, state.actor_id)
        if event_type == "VOTE_CAST" and election:
            valence = 0.0
            tags.append("badge_election")
        if content:
            state.episodic.append(
                EpisodicMemory(
                    memory_id=str(event.get("id") or f"event:{seq}"),
                    event_seq=seq,
                    day=day,
                    phase=phase,
                    kind=event_type.lower(),
                    content=content[:1200],
                    source=source,
                    importance=importance,
                    valence=valence,
                    actor_ids=actor_ids,
                    tags=tags,
                )
            )

        if payload.get("kind") == "seer_result":
            self._remember_check(state, event)
            response = self.settings.dynamics["event_response_scale"] * dynamics.emotional_sensitivity
            state.affect.confidence += response
            state.affect.dominance += response / 2

        if event_type == "VOTE_CAST" and phase == "DAY_VOTE" and not election:
            voter_id = str(payload.get("voter_id") or "")
            target_id = str(payload.get("target_id") or "")
            if not payload.get("is_pk_vote"):
                self._check_vote_commitment(state, voter_id, target_id, day, seq, dynamics)
            if target_id == state.actor_id and voter_id and voter_id != state.actor_id:
                relation = state.relationships.setdefault(voter_id, RelationshipState(player_id=voter_id))
                response = self.settings.dynamics["event_response_scale"] * dynamics.social_sensitivity
                relation.trust -= response
                relation.threat += response
                relation.perceived_attitude -= response
                relation.last_updated_seq = seq
                relation.normalize()
                emotional = self.settings.dynamics["event_response_scale"] * dynamics.emotional_sensitivity
                state.affect.social_pressure += emotional
                state.affect.arousal += emotional * 0.75
                state.affect.fear += emotional * 0.5
                state.affect.valence -= emotional * 0.5

        if event_type == "CHAT_MESSAGE":
            actor_id = str(payload.get("actor_id") or "")
            speech = str(payload.get("speech") or "")
            interpretation = self.speech.interpret(
                event_id=str(event.get("id") or f"event:{seq}"),
                event_seq=seq,
                speaker_id=actor_id,
                speech=speech,
                players=list(request.information_state.observation.get("players") or []),
                existing_claims=state.claims,
            )
            state.evidence_graph.extend(interpretation.edges)
            alignment = request.domain_metadata.get("alignment")
            for claim in interpretation.claims:
                self._apply_claim(state, claim, dynamics, alignment)
                state.claims.append(claim)
            self_name = str(request.information_state.observation.get("self_player", {}).get("name") or "")
            if actor_id and actor_id != state.actor_id and self_name and self_name in speech:
                relation = state.relationships.setdefault(actor_id, RelationshipState(player_id=actor_id))
                response = self.settings.dynamics["event_response_scale"] * dynamics.social_sensitivity
                relation.influence += response * 0.35
                relation.last_updated_seq = seq
                relation.normalize()
                state.affect.social_pressure += response * dynamics.emotional_sensitivity * 0.25

        if event_type == "PLAYER_DIED":
            if (
                event.get("visibility") == "public"
                and payload.get("reason") == "vote"
                and payload.get("revealed_camp") in ("wolf", "village")
                and payload.get("player_id")
            ):
                self._review_public_exile(state, payload["player_id"], payload["revealed_camp"], seq, dynamics)
            response = self.settings.dynamics["event_response_scale"] * dynamics.emotional_sensitivity
            state.affect.fear += response
            state.affect.arousal += response * 0.7
            state.affect.valence -= response * 0.6

    def _apply_claim(
        self, state: ActorMemoryState, claim: SpeechClaim, dynamics: CognitiveDynamics, alignment: str | None = None
    ) -> None:
        if not claim.target_id or claim.speaker_id == state.actor_id:
            return
        if claim.kind == "contradiction":
            speaker_belief = state.beliefs.setdefault(claim.speaker_id, BeliefState(player_id=claim.speaker_id))
            self._update_belief(speaker_belief, 0.75, claim.confidence, claim.evidence_text, claim.event_seq)
            relation = state.relationships.setdefault(
                claim.speaker_id,
                RelationshipState(player_id=claim.speaker_id),
            )
            relation.trust -= 0.2 * claim.confidence * dynamics.social_sensitivity
            relation.threat += 0.1 * claim.confidence
            relation.last_updated_seq = claim.event_seq
            relation.normalize()
            return
        if claim.kind not in {"check_claim", "stance", "vote_commitment"}:
            return
        # 同一人重复相同判断仍保留原话，但不能按多名独立证人累加。
        if any(
            prior.speaker_id == claim.speaker_id
            and prior.target_id == claim.target_id
            and prior.kind == claim.kind
            and prior.value == claim.value
            and not prior.retracted
            and not prior.contradicted
            for prior in reversed(state.claims)
        ):
            return
        target = state.beliefs.get(claim.target_id)
        speaker_relation = state.relationships.get(claim.speaker_id)
        if claim.target_id == state.actor_id or (target and target.private_result):
            # 只有本席知道这份报验与自己的身份或私验冲突，不能把冲突写成公开事实。
            known = alignment if claim.target_id == state.actor_id else target.private_result
            if known and claim.kind == "check_claim" and speaker_relation:
                expected = "wolf" if known in {"wolf", "teammate"} else "village"
                if claim.value != expected:
                    speaker_relation.trust -= (
                        self.settings.dynamics["event_response_scale"] * dynamics.social_sensitivity
                    )
                    speaker_relation.last_updated_seq = claim.event_seq
                    speaker_relation.normalize()
            return
        if target is None:
            return
        trust = speaker_relation.trust if speaker_relation is not None else 0.0
        credibility = max(0.35, min(1.35, 0.8 + trust * 0.35))
        kind_weight = {"check_claim": 1.05, "stance": 0.5, "vote_commitment": 0.22}[claim.kind]
        evidence_strength = claim.polarity * claim.confidence * credibility * kind_weight
        self._update_belief(target, evidence_strength, claim.confidence, claim.evidence_text, claim.event_seq)

    @staticmethod
    def _update_belief(
        belief: BeliefState,
        evidence_strength: float,
        confidence: float,
        evidence: str,
        event_seq: int,
    ) -> None:
        if belief.private_result:
            return
        probability = max(0.01, min(0.99, belief.wolf_probability))
        log_odds = math.log(probability / (1.0 - probability)) + evidence_strength
        belief.wolf_probability = 1.0 / (1.0 + math.exp(-log_odds))
        belief.confidence = min(1.0, belief.confidence + abs(evidence_strength) * 0.16 * confidence)
        bucket = belief.evidence_for if evidence_strength >= 0 else belief.evidence_against
        bucket.append(evidence[:300])
        belief.last_updated_seq = event_seq
        belief.normalize()

    def _check_vote_commitment(
        self,
        state: ActorMemoryState,
        voter_id: str,
        target_id: str,
        day: int,
        seq: int,
        dynamics: CognitiveDynamics,
    ) -> None:
        if not voter_id or voter_id == state.actor_id or not target_id or not day:
            return
        commitment = next(
            (
                claim
                for claim in reversed(state.claims)
                if claim.speaker_id == voter_id and claim.kind == "vote_commitment"
            ),
            None,
        )
        if commitment is None or commitment.retracted or commitment.contradicted:
            return
        # 旧存档的发言也有日次和阶段。原始发言已移出记忆时，不猜测承诺属于哪轮。
        if not any(
            item.event_seq == commitment.event_seq
            and item.day == day
            and item.kind == "chat_message"
            and item.source == "public"
            and item.phase in {"DAY_SPEECH", "DAY_SHERIFF_CLOSING"}
            for item in reversed(state.episodic)
        ):
            return
        if commitment.target_id == target_id:
            relation = state.relationships.setdefault(voter_id, RelationshipState(player_id=voter_id))
            relation.trust += self.settings.dynamics["event_response_scale"] * dynamics.social_sensitivity * 0.5
            relation.last_updated_seq = seq
            relation.normalize()
            return
        commitment.contradicted = True
        evidence = f"Vote contradicted prior commitment to {commitment.target_id}: actual target {target_id}"
        contradiction = SpeechClaim(
            claim_id=f"vote:{seq}:contradiction:{voter_id}",
            event_seq=seq,
            speaker_id=voter_id,
            kind="contradiction",
            target_id=voter_id,
            value="vote_commitment_broken",
            polarity=0.85,
            confidence=0.9,
            evidence_text=evidence,
            contradicted=True,
        )
        state.claims.append(contradiction)
        self._apply_claim(state, contradiction, dynamics)

    def _event_memory(
        self,
        event_type: str,
        payload: dict[str, Any],
        actor_id: str,
    ) -> tuple[str, float, float, list[str], list[str]]:
        if event_type == "CHAT_MESSAGE":
            speaker = str(payload.get("actor_name") or payload.get("actor_id") or "Unknown")
            speech = str(payload.get("speech") or "").strip()
            return (
                f"{speaker} said: {speech}" if speech else "",
                self.settings.event_salience["speech"],
                0.0,
                [str(payload.get("actor_id") or "")],
                ["speech"],
            )
        if event_type == "VOTE_CAST":
            voter = str(payload.get("voter_name") or payload.get("voter_id") or "Unknown")
            target = str(payload.get("target_name") or payload.get("target_id") or "Unknown")
            ids = [str(item) for item in (payload.get("voter_id"), payload.get("target_id")) if item]
            valence = -self.settings.dynamics["event_response_scale"] if payload.get("target_id") == actor_id else 0.0
            return f"{voter} voted for {target}", self.settings.event_salience["vote"], valence, ids, ["vote"]
        if event_type == "PLAYER_DIED":
            player = str(payload.get("player_name") or payload.get("player_id") or "Unknown")
            return (
                f"{player} died ({payload.get('reason') or 'unknown cause'})",
                self.settings.event_salience["death"],
                -self.settings.event_salience["death"] / 2,
                [str(payload.get("player_id") or "")],
                ["death"],
            )
        if event_type == "PRIVATE_INFO":
            kind = str(payload.get("kind") or "private_information")
            message = str(payload.get("message") or "").strip()
            if kind == "seer_result":
                target = str(payload.get("target_name") or payload.get("target_id") or "Unknown")
                message = f"My divine result says {target} is {'wolf' if payload.get('is_wolf') else 'not wolf'}"
            ids = [str(item) for item in (payload.get("actor_id"), payload.get("target_id")) if item]
            importance = self.settings.event_salience[
                "role_certainty" if kind in {"role_assignment", "seer_result"} else "private_information"
            ]
            return message or f"Private information: {kind}", importance, importance / 10, ids, ["private", kind]
        if event_type in {"HUNTER_SHOT", "WHITE_WOLF_KING_BOOM", "GAME_END"}:
            importance = self.settings.event_salience["decisive_action"]
            return str(payload.get("message") or payload), importance, -importance / 3, [], [event_type.lower()]
        return "", 0.0, 0.0, [], []

    def _refresh_goals(self, state: ActorMemoryState, request: DecisionRequest) -> None:
        role = str(request.domain_metadata.get("role") or "")
        day = int(request.domain_metadata.get("day") or 0)
        base = {
            "Werewolf": "Protect the wolf team while steering public suspicion toward non-wolves.",
            "WhiteWolfKing": "Protect the wolf team and preserve a high-impact self-detonation opportunity.",
            "Seer": "Convert private checks into credible public information without wasting future checks.",
            "Witch": "Preserve limited medicine and use it only when its expected impact is high.",
            "Guard": "Protect likely village power while avoiding an illegal repeated guard.",
            "Hunter": "Build a reliable target model in case a shot becomes available.",
            "Idiot": "Help the village while managing the risk of being voted out.",
            "Villager": "Identify wolves through claims, votes, consistency, and social behavior.",
        }.get(role, "Advance the objectives of my alignment using only information visible to me.")
        decision_goal = f"Make a coherent {request.decision_point.kind} decision from current evidence."
        state.goals = [
            GoalState("role-objective", base, 1.0, created_day=0),
            GoalState("current-decision", decision_goal, 0.9, created_day=day, expires_day=day),
        ]

    def _refresh_working_memory(self, state: ActorMemoryState, dynamics: CognitiveDynamics) -> None:
        chunks: list[str] = []
        strong_beliefs = sorted(
            state.beliefs.values(),
            key=lambda item: abs(item.wolf_probability - 0.5) * item.confidence,
            reverse=True,
        )
        for belief in strong_beliefs[:2]:
            if belief.confidence >= 0.25:
                chunks.append(
                    f"Belief about {belief.player_id}: wolf_probability={belief.wolf_probability:.2f}, confidence={belief.confidence:.2f}"
                )
        threats = sorted(state.relationships.values(), key=lambda item: item.threat, reverse=True)
        if threats and threats[0].threat >= 0.15:
            chunks.append(f"Social threat: {threats[0].player_id} threat={threats[0].threat:.2f}")
        private = [memory for memory in reversed(state.episodic) if memory.source == "private"]
        if private:
            chunks.append(f"Important private fact: {private[0].content}")
        for goal in state.goals:
            if goal.status == "active":
                chunks.append(f"Goal: {goal.description}")
        if state.last_action:
            chunks.append(
                f"Previous action: {state.last_action.get('action_type')} {state.last_action.get('target_id') or ''}".strip()
            )
        contradictions = [claim for claim in reversed(state.claims) if claim.kind == "contradiction"]
        if contradictions:
            chunks.append(f"Observed contradiction: {contradictions[0].evidence_text}")
        state.working_memory = chunks[: dynamics.working_chunk_limit]

    @staticmethod
    def _decay_between_days(
        state: ActorMemoryState,
        elapsed_days: int,
        dynamics: CognitiveDynamics,
    ) -> None:
        factor = dynamics.day_decay ** max(1, elapsed_days)
        state.affect.arousal *= factor
        state.affect.fear *= factor
        state.affect.anger *= factor
        state.affect.social_pressure *= factor
        state.affect.valence *= factor
        for relation in state.relationships.values():
            relation.threat *= dynamics.social_decay**elapsed_days
            relation.perceived_attitude *= dynamics.social_decay**elapsed_days
            relation.normalize()

    @staticmethod
    def _tokens(text: str) -> set[str]:
        tokens = {token.lower() for token in _WORD_RE.findall(text) if len(token) > 1}
        for phrase in _CJK_RE.findall(text):
            tokens.update(phrase[index : index + 2] for index in range(len(phrase) - 1))
        return tokens

    def _query_terms(self, request: DecisionRequest, state: ActorMemoryState) -> set[str]:
        observation = request.information_state.observation
        parts = [
            request.decision_point.kind,
            str(request.domain_metadata.get("role") or ""),
            str(request.domain_metadata.get("phase") or ""),
            " ".join(str(item.get("name") or item.get("id") or "") for item in observation.get("legal_targets") or []),
        ]
        history = sorted(
            request.information_state.visible_history,
            key=lambda event: int(event.get("seq") or 0),
        )
        for event in history[-4:]:
            payload = dict(event.get("payload") or {})
            event_type = str(event.get("type") or "")
            if event_type == "CHAT_MESSAGE":
                parts.extend(
                    [
                        str(payload.get("actor_name") or payload.get("speaker_name") or ""),
                        str(payload.get("speech") or payload.get("message") or "")[:400],
                    ]
                )
            elif event_type in {"VOTE_CAST", "PLAYER_DIED", "PRIVATE_INFO"}:
                parts.extend(
                    str(payload.get(key) or "") for key in ("voter_name", "target_name", "player_name", "message")
                )
        for claim in state.claims[-6:]:
            parts.extend([str(claim.value), claim.evidence_text[:240]])
        parts.extend(goal.description for goal in state.goals if goal.status == "active")
        return self._tokens(" ".join(parts))

    @staticmethod
    def _overlap(left: set[str], right: set[str]) -> float:
        if not left or not right:
            return 0.0
        return len(left & right) / max(1, len(left | right))
