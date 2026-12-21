"""An optional assessment must not turn a partial response into evidence."""

import json
from dataclasses import replace

import pytest

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSpace
from backend.agent_harness import AgentHarness
from backend.domains.werewolf.planner import LLMActionPlanner
from tests.test_public_discussion import request


class Client:
    supports_tool_calling = False

    def __init__(self, content, finish):
        self.assessment = {"message": {"content": content}, "finish_reason": finish}
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)
        if len(self.calls) == 1:
            return {"choices": [self.assessment]}
        choice = json.dumps({"option_id": "keep", "response": {}, "reasoning": "证据不足"})
        return {"choices": [{"message": {"content": choice}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("kind", ["witch", "shoot", "boom", "transfer_badge"])
@pytest.mark.parametrize(
    ("content", "finish", "retain"),
    [("未完成的片段", "length", False), (" ", "stop", False), ("证据不足，先保留。", "stop", True)],
)
def test_only_complete_short_assessments_reach_the_final_choice(kind, content, finish, retain):
    req = request(kind=kind)
    req = replace(
        req,
        budget=replace(req.budget, max_steps=2),
        action_space=ActionSpace((ActionOption("keep", "skip"), ActionOption("use", "shoot", {"target_id": "id3"}))),
    )
    client = Client(content, finish)
    planner = LLMActionPlanner(client)
    observed = []
    planner.on_completion = lambda *args: observed.append(args[-2:])
    result = AgentHarness(planner).run(req)
    assert result.status == "completed" and result.action.option_id == "keep"
    assert observed == [("deliberation", finish == "length"), ("initial", False)]
    wire = json.loads(client.calls[1][1]["content"].split("\n")[-1])
    assert wire["decision_context"]["current_task"]["prior_reflections"] == ([content] if retain else [])
    assert [o["option_id"] for o in wire["action_options"]] == ["keep", "use"]
