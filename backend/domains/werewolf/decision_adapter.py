from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from typing import Any

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import ActionSpace
from backend.agent_harness.contracts import ActorRef
from backend.agent_harness.contracts import DecisionPoint
from backend.agent_harness.contracts import DecisionRequest
from backend.agent_harness.contracts import HarnessBudget
from backend.agent_harness.contracts import HarnessResult
from backend.agent_harness.contracts import InformationState
from backend.agent_harness.contracts import MemoryScope
from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.capabilities import EVIDENCE_SKILL
from backend.domains.werewolf.capabilities import EVIDENCE_TOOL
from backend.domains.werewolf.capabilities import role_skill_name
from backend.domains.werewolf.vote_preview import public_pledges
from backend.domains.werewolf.vote_preview import vote_preview
from backend.engine.models import ActionType
from backend.engine.models import Decision
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.visibility import PlayerView

_SPEECH_REQUESTS = {"TALK", "BADGE_SPEECH", "PK_SPEECH", "SHERIFF_CLOSING", "LAST_WORDS"}
_CHALLENGE_REQUESTS = {"TALK", "BADGE_SPEECH", "PK_SPEECH", "SHERIFF_CLOSING"}
_TARGET_ACTIONS = {
    "BADGE_ELECTION": ActionType.VOTE,
    "VOTE": ActionType.VOTE,
    "GUARD": ActionType.GUARD,
    "WOLF_TEAM_VOTE": ActionType.ATTACK,
    "DIVINE": ActionType.DIVINE,
    "SHOOT": ActionType.SHOOT,
    "BOOM": ActionType.BOOM,
    "TRANSFER_BADGE": ActionType.VOTE,
}
_DELIBERATIVE_REQUESTS = {"WITCH", "SHOOT", "BOOM", "TRANSFER_BADGE"}
_REASONING_EVENT_TYPES = {
    "CHAT_MESSAGE",
    "VOTE_CAST",
    "PLAYER_DIED",
    "PRIVATE_INFO",
    "HUNTER_SHOT",
    "WHITE_WOLF_KING_BOOM",
    "GAME_END",
}


def pack_proposals(actor, day, phase, known_wolves, players, private_events, legal) -> list[dict]:
    """Only legal teammate targets visible to this actor, never private reasoning."""
    pack = {w["id"]: w["seat"] for w in known_wolves if w.get("alive")}
    targets = {p["id"]: p["seat"] for p in players if p["id"] in legal}
    proposals = {}
    for event in private_events:
        data = event.get("payload") or {}
        voter, target = data.get("actor_id"), data.get("target_id")
        if (
            event.get("type") == "NIGHT_ACTION"
            and event.get("day") == day
            and event.get("phase") == phase == "NIGHT_WOLF_ACTION"
            and data.get("kind") == "wolf_attack_vote"
            and voter in pack
            and voter != actor
            and target in targets
            and target not in pack
        ):
            proposals[voter] = {"from_seat": pack[voter], "target_seat": targets[target]}
    return list(proposals.values())


class WerewolfDecisionAdapter:
    """Translate role-safe engine views into portable harness contracts."""

    environment_id = "werewolf"

    def build_request(
        self,
        state: GameState,
        player: Player,
        view: PlayerView,
        request_kind: str,
        *,
        agent_definition_id: str,
        agent_profile: dict[str, Any] | None = None,
        simultaneous_group_id: str | None = None,
        deadline_ms: int = 30_000,
    ) -> DecisionRequest:
        options = self._action_options(state, player, view, request_kind)
        profile = dict(agent_profile or {})
        strategy_bias = profile.pop("strategy_bias", None)
        strategy_version = profile.pop("strategy_version", None)
        harness_mode = str(profile.get("harness_mode") or "direct").strip().lower()
        if harness_mode not in {"direct", "agentic"}:
            harness_mode = "direct"
        agentic = harness_mode == "agentic"
        # Public discussion gets one bounded, optional skill load by default.
        # Other decision types retain the existing direct, single-call path.
        challenge_skill_enabled = bool(profile.pop("challenge_skill_enabled", True))
        discussion_skills = request_kind in _CHALLENGE_REQUESTS and challenge_skill_enabled
        skill_scope = {EVIDENCE_SKILL, role_skill_name(player.role.value)} if agentic else set()
        if discussion_skills:
            skill_scope.add(CHALLENGE_SKILL)
        knowledge_context = ()
        if strategy_version == "advice-v2" and isinstance(strategy_bias, dict):
            strategy_bias = strategy_bias.get(view.phase, [])
        if strategy_bias:
            knowledge_context = (
                {
                    "scope": "cross_episode",
                    "source": "track_c",
                    "version": str(strategy_version or "unversioned"),
                    "content": strategy_bias,
                },
            )
        observation = {
            "player_id": view.player_id,
            "day": view.day,
            "phase": view.phase,
            "self_player": self._compact_player(view.self_player, include_private=True),
            "players": [self._compact_player(item) for item in view.players],
            "known_wolves": [self._compact_player(item, include_private=True) for item in view.known_wolves],
            "observations": view.observations,
            "legal_targets": view.legal_targets,
        }
        if request_kind == "SHERIFF_CLOSING" and view.phase == "DAY_SHERIFF_CLOSING":
            # Compute before the actor's recent-event window is applied, including
            # later withdrawals even when the original pledge has been compacted.
            if pledges := public_pledges(view):
                seats = {p["id"]: p["seat"] for p in view.players}
                observation["public_pledges"] = {str(seats[v]): seats[t] for v, t in pledges.items()}
        if request_kind == "VOTE" and player.id in view.day_vote_weights:
            observation["vote_rules"] = {
                "my_weight": view.day_vote_weights[player.id],
                "sheriff_seat": next(
                    (p["seat"] for p in view.players if view.day_vote_weights.get(p["id"]) == 1.5), None
                ),
                "is_pk_vote": view.is_pk_vote,
            }
            if preview := vote_preview(view, options):
                observation["vote_preview"] = preview
        if request_kind == "WOLF_TEAM_VOTE" and view.known_wolves:
            # NIGHT_ACTION contains reasoning and provider data. Forward only the
            # seats of actual votes delivered to this actor for this decision.
            observation["pack_proposals"] = pack_proposals(
                player.id,
                view.day,
                view.phase,
                view.known_wolves,
                view.players,
                view.private_events,
                {o.parameters.get("target_id") for o in options},
            )
        # The engine and old checkpoints use TALK for both public rounds.
        # Keep the replay key stable while giving the planner the actual speaking task.
        decision_kind = "PK_SPEECH" if request_kind == "TALK" and state.phase == Phase.DAY_PK_SPEECH else request_kind
        sequence = int(state.phase_cursor.get("__decision_sequence__", len(state.decision_records))) + 1
        state.phase_cursor["__decision_sequence__"] = sequence
        return DecisionRequest(
            # The request must be reproducible after a worker restart. A
            # random suffix would turn a retry of the same decision into a
            # second model request with no idempotency key.
            request_id=f"{state.id}:{sequence}:{player.id}:{request_kind}",
            environment_id=self.environment_id,
            episode_id=state.id,
            actor=ActorRef(actor_id=player.id, agent_definition_id=agent_definition_id),
            decision_point=DecisionPoint(
                kind=f"werewolf.{decision_kind.lower()}",
                sequence=sequence,
                simultaneous_group_id=simultaneous_group_id,
            ),
            information_state=InformationState(
                schema_id="werewolf.player-view",
                schema_version="1",
                observation=observation,
                visible_history=self._visible_history(view),
            ),
            action_space=ActionSpace(options=tuple(options)),
            memory_scope=MemoryScope(namespace="match", episode_id=state.id, actor_id=player.id),
            knowledge_context=knowledge_context,
            skill_scope=frozenset(skill_scope),
            tool_scope=frozenset({EVIDENCE_TOOL}) if agentic else frozenset(),
            policy_tags=frozenset({"role-safe-view", "environment-owned-actions"}),
            agent_profile=profile,
            domain_metadata={
                "request_kind": request_kind,
                "role": player.role.value,
                "alignment": player.alignment.value,
                "day": state.day,
                "phase": state.phase.value,
                "harness_mode": harness_mode,
                "strategy_version": str(strategy_version or "baseline"),
                "player_count": len(state.players),
                "role_configuration": dict(Counter(item.role.value for item in state.players)),
            },
            budget=HarnessBudget(
                max_steps=(4 if request_kind in _DELIBERATIVE_REQUESTS else 3)
                if agentic or discussion_skills
                else (2 if request_kind in _DELIBERATIVE_REQUESTS else 1),
                max_tool_calls=1 if agentic else 0,
                max_skill_loads=2 if agentic else 1 if discussion_skills else 0,
                max_output_tokens=self._output_token_budget(request_kind, len(options)),
                deadline_ms=deadline_ms,
            ),
        )

    def _reasoning_events(self, events: list[dict]) -> tuple[dict, ...]:
        return tuple(self._compact_event(e) for e in events if e.get("type") in _REASONING_EVENT_TYPES)

    def _visible_history(self, view: PlayerView) -> tuple[dict, ...]:
        return self._reasoning_events(view.public_events) + self._reasoning_events(view.private_events)

    @staticmethod
    def _compact_player(player: dict[str, Any], *, include_private: bool = False) -> dict[str, Any]:
        compact = {key: player[key] for key in ("id", "seat", "name", "alive") if key in player}
        persona = dict(player.get("persona") or {})
        if persona:
            compact["persona"] = {key: persona[key] for key in ("style_label", "mbti") if persona.get(key)}
        if include_private:
            for key in ("role", "alignment"):
                if key in player:
                    compact[key] = player[key]
        return compact

    @staticmethod
    def _compact_event(event: dict[str, Any]) -> dict[str, Any]:
        payload = dict(event.get("payload") or {})
        allowed_payload = {
            key: payload[key]
            for key in (
                "actor_id",
                "actor_name",
                "speaker_id",
                "speaker_name",
                "voter_id",
                "voter_name",
                "vote_weight",
                "is_pk_vote",
                "badge_election",
                "target_id",
                "target_name",
                "player_id",
                "player_name",
                "speech",
                "message",
                "reason",
                "kind",
                "is_wolf",
                "revealed_camp",
            )
            if key in payload
        }
        return {
            "id": event.get("id"),
            "seq": event.get("seq"),
            "day": event.get("day"),
            "phase": event.get("phase"),
            "type": event.get("type"),
            "visibility": event.get("visibility"),
            "payload": allowed_payload,
        }

    @staticmethod
    def _output_token_budget(request_kind: str, option_count: int) -> int:
        if request_kind in _SPEECH_REQUESTS:
            return min(560, 360 + option_count * 12)
        if request_kind in _DELIBERATIVE_REQUESTS:
            return min(360, 220 + option_count * 12)
        return min(280, 140 + option_count * 10)

    def to_engine_decisions(
        self,
        player: Player,
        request: DecisionRequest,
        result: HarnessResult,
    ) -> list[Decision]:
        if result.status != "completed" or result.action is None:
            raise RuntimeError(f"Agent harness failed for {request.request_id}: {result.error or result.status}")
        action = result.action
        fallback_used = bool(action.metadata.get("fallback_used") or action.metadata.get("fallback"))
        fallback_reason = action.metadata.get("fallback_error") or action.metadata.get("fallback_reason")
        event_types = [event.event_type for event in result.events]
        metadata = {
            "source": "agent_harness",
            "model_backed": bool(action.metadata.get("model") or action.metadata.get("provider")),
            "harness_request_id": request.request_id,
            "harness_option_id": action.option_id,
            "harness_event_count": len(result.events),
            "harness_event_types": event_types,
            "harness_loaded_skills": list(result.loaded_skills),
            "harness_trace_storage": "agent_harness_events",
            "candidate_actions": [
                {"option_id": option.option_id, **option.parameters} for option in request.action_space.options
            ],
            **action.metadata,
            "strategy_version": request.domain_metadata.get("strategy_version", "unknown"),
            "cross_episode_tips": sum(
                len(k["content"]) for k in request.knowledge_context if k.get("version") == "advice-v2"
            ),
            "fallback": fallback_used,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
        }
        reasoning = action.reasoning

        if action.action_type == "talk":
            return [
                Decision(
                    player.id,
                    ActionType.TALK,
                    speech=str(action.response.get("speech") or "").strip(),
                    reasoning=reasoning,
                    metadata=metadata,
                )
            ]
        if action.action_type == "witch_hold":
            return [Decision(player.id, ActionType.SKIP, reasoning=reasoning, metadata=metadata)]
        if action.action_type == "witch_save":
            return [
                Decision(
                    player.id,
                    ActionType.WITCH_SAVE,
                    target_id=str(action.parameters["target_id"]),
                    reasoning=reasoning,
                    metadata=metadata,
                )
            ]
        if action.action_type == "witch_poison":
            return [
                Decision(
                    player.id,
                    ActionType.WITCH_POISON,
                    target_id=str(action.parameters["target_id"]),
                    reasoning=reasoning,
                    metadata=metadata,
                )
            ]
        if action.action_type == "witch_save_and_poison":
            return [
                Decision(
                    player.id,
                    ActionType.WITCH_SAVE,
                    target_id=str(action.parameters["save_target_id"]),
                    reasoning=reasoning,
                    metadata=metadata,
                ),
                Decision(
                    player.id,
                    ActionType.WITCH_POISON,
                    target_id=str(action.parameters["poison_target_id"]),
                    reasoning=reasoning,
                    metadata=metadata,
                ),
            ]
        if action.action_type == ActionType.SKIP.value:
            return [Decision(player.id, ActionType.SKIP, reasoning=reasoning, metadata=metadata)]
        return [
            Decision(
                player.id,
                ActionType(action.action_type),
                target_id=str(action.parameters.get("target_id") or "") or None,
                reasoning=reasoning,
                metadata=metadata,
            )
        ]

    def _action_options(
        self,
        state: GameState,
        player: Player,
        view: PlayerView,
        request_kind: str,
    ) -> list[ActionOption]:
        if request_kind in _SPEECH_REQUESTS:
            return [
                ActionOption(
                    option_id="talk",
                    action_type="talk",
                    response_schema={
                        "type": "object",
                        "properties": {"speech": {"type": "string", "minLength": 1, "maxLength": 2000}},
                        "required": ["speech"],
                        "additionalProperties": False,
                    },
                    model_hint="Speak only from the supplied actor-visible information.",
                )
            ]
        if request_kind == "WITCH":
            return self._witch_options(state, player)
        action_type = _TARGET_ACTIONS.get(request_kind)
        if action_type is None:
            raise ValueError(f"Unsupported werewolf decision request: {request_kind}")
        options = [
            ActionOption(
                option_id=f"{action_type.value}:{target_id}",
                action_type=action_type.value,
                parameters={"target_id": target_id},
                model_hint=(
                    "Choose this server-generated legal target: "
                    + next(
                        (
                            str(target.get("name") or target_id)
                            for target in view.legal_targets
                            if str(target.get("id")) == target_id
                        ),
                        target_id,
                    )
                ),
            )
            for target_id in self._target_ids(state, player, view, request_kind)
        ]
        if request_kind in {"BOOM", "TRANSFER_BADGE"}:
            options.append(ActionOption(option_id="skip", action_type=ActionType.SKIP.value))
        if not options:
            options.append(ActionOption(option_id="skip", action_type=ActionType.SKIP.value))
        return options

    @staticmethod
    def _target_ids(state: GameState, player: Player, view: PlayerView, request_kind: str) -> list[str]:
        if request_kind == "BADGE_ELECTION":
            allowed = set(state.badge.candidates)
        elif request_kind == "VOTE" and state.pk_targets:
            allowed = set(state.pk_targets)
        elif request_kind == "TRANSFER_BADGE":
            allowed = {target.id for target in state.alive_players if target.id != player.id}
        else:
            allowed = {str(target["id"]) for target in view.legal_targets}
        if request_kind == "GUARD" and state.night_actions.last_guard_target_id:
            allowed.discard(state.night_actions.last_guard_target_id)
        return [target.id for target in state.alive_players if target.id in allowed]

    @staticmethod
    def _witch_options(state: GameState, player: Player) -> list[ActionOption]:
        options = [ActionOption(option_id="witch:hold", action_type="witch_hold")]
        victim_id = state.night_actions.wolf_target_id
        can_save = bool(victim_id and not state.abilities.witch_heal_used)
        poison_targets = [
            target.id
            for target in state.alive_players
            if target.id != player.id and not state.abilities.witch_poison_used
        ]
        if can_save:
            options.append(
                ActionOption(
                    option_id=f"witch:save:{victim_id}",
                    action_type="witch_save",
                    parameters={"target_id": victim_id},
                )
            )
        for target_id in poison_targets:
            options.append(
                ActionOption(
                    option_id=f"witch:poison:{target_id}",
                    action_type="witch_poison",
                    parameters={"target_id": target_id},
                )
            )
            if can_save:
                options.append(
                    ActionOption(
                        option_id=f"witch:save:{victim_id}:poison:{target_id}",
                        action_type="witch_save_and_poison",
                        parameters={"save_target_id": victim_id, "poison_target_id": target_id},
                    )
                )
        return options

    @staticmethod
    def view_record(view: PlayerView) -> dict[str, Any]:
        return asdict(view)
