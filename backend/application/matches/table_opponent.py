"""A single optional harness seat. Replay only approved actions, never prompts or raw completions."""

import time
from dataclasses import replace

from backend.agent_harness import AgentHarness
from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import DecisionRequest
from backend.core.errors import ServiceError
from backend.domains.werewolf.capabilities import build_skill_registry
from backend.domains.werewolf.discussion import directly_addressed
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.domains.werewolf.table_roleplay import profile
from backend.infrastructure.table_model import TableModel
from backend.infrastructure.table_model import endpoint

_KINDS = {"BADGE_SPEECH", "BADGE_ELECTION", "TALK", "PK_SPEECH", "SHERIFF_CLOSING", "VOTE", "LAST_WORDS"}
_MAX_DECISIONS = 24
_TURN_SECONDS = 11


def _stale() -> ServiceError:
    return ServiceError(409, "table_version", "模型席记录与当前牌局不一致，请重新开局")


class TableOpponent:
    seat = 2
    replay_only = False

    def __init__(self, records: list[dict], revision: int):
        self.records = records
        self.revision = revision
        self.index = 0
        self.deadline = time.monotonic() + _TURN_SECONDS

    @property
    def provider(self) -> str:
        # Legacy model actions predate cloud support and were always loopback.
        return self.records[self.index - 1].get("provider", "loopback")

    def project(self) -> dict:
        if self.index != len(self.records):
            raise _stale()
        fallbacks = sum(item["fallback"] for item in self.records)
        return {"seat": self.seat, "decisions": self.index - fallbacks, "fallbacks": fallbacks}

    def supports(self, request: DecisionRequest) -> bool:
        return request.actor.actor_id == str(self.seat) and request.domain_metadata["request_kind"] in _KINDS

    def choose(self, request: DecisionRequest, cursor: int) -> tuple[ActionOption, str] | None:
        if not self.supports(request):
            return None
        kind = request.domain_metadata["request_kind"]
        key = [cursor, request.decision_point.sequence, request.domain_metadata["phase"], kind]
        if self.index < len(self.records):
            item = self.records[self.index]
            if item["key"] != key:
                raise _stale()
        else:
            if self.replay_only or cursor != self.revision:
                raise _stale()
            choice = self._infer(request) if self.index < _MAX_DECISIONS else None
            item = {"key": key, "fallback": choice is None, **(choice or {})}
            self.records.append(item)
        self.index += 1
        if item["fallback"]:
            return None
        option = next((o for o in request.action_space.options if o.option_id == item["option"]), None)
        if not option:
            raise _stale()
        return option, item["speech"]

    def _infer(self, request: DecisionRequest) -> dict | None:
        address = endpoint()
        remaining = int(1000 * (self.deadline - time.monotonic()))
        if not address or remaining < 100:
            return None
        client = TableModel(*address, deadline=self.deadline)
        # The estimator reserves space for the whole private fact set and every legal
        # target before pruning. A late vote may need over 6,500 estimated units.
        budget = 10000 if request.domain_metadata["request_kind"] in {"VOTE", "BADGE_ELECTION"} else 4096
        harness = AgentHarness(
            LLMActionPlanner(client, temperature=0, input_token_budget=budget), skills=build_skill_registry()
        )
        voice = profile(self.seat)
        persona = {"style_label": voice["style"], "reasoning_style": voice["habit"]}
        # Numeric actor IDs already are the public seat numbers. Use them as
        # labels so public speech filtering never rewrites “12号” as two names.
        state = request.information_state
        observation = dict(state.observation)
        for field in ("players", "known_wolves", "legal_targets"):
            observation[field] = [dict(p, name=p["id"]) for p in observation[field]]
        observation["self_player"] = dict(observation["self_player"], name=str(self.seat))
        # A click on “press” addresses a seat even when the player types only
        # “你打算投谁？”. Supply the addressee to the discussion skill without
        # changing the public transcript or the shared adapter's event cache.
        history = list(state.visible_history)
        for i in reversed(range(len(history))):
            event = history[i]
            if event["visibility"] != "public":
                continue
            payload = event["payload"]
            if payload.get("kind") == "question" and payload.get("target_id") == request.actor.actor_id:
                text = payload["speech"]
                if not directly_addressed(text, self.seat, ""):
                    history[i] = {**event, "payload": {**payload, "speech": f"{self.seat}号，{text}"}}
            break
        prepared = replace(
            request,
            actor=replace(request.actor, agent_definition_id=f"quick:{client.provider}"),
            information_state=replace(state, observation=observation, visible_history=tuple(history)),
            budget=replace(request.budget, deadline_ms=remaining),
            agent_profile={"persona": persona},
        )
        result = harness.run(prepared)
        action = result.action
        if result.status != "completed" or not action or time.monotonic() >= self.deadline:
            return None
        if any(action.metadata.get(flag) for flag in ("fallback_used", "speech_rewritten", "policy_overridden")):
            return None
        speech = action.response.get("speech", "").strip()
        if action.action_type == "talk" and (not speech or len(speech) > 140):
            return None
        return {"option": action.option_id, "speech": speech, "provider": client.provider}
