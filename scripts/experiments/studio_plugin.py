"""Server-configured trusted Python agents, one instance per seat."""

import hashlib
import json
import os
import re
import types
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path


def registry():
    entries = json.loads(os.getenv("STUDIO_AGENTS") or "{}")
    return {
        "agent:" + name: Path(path)
        for name, path in entries.items()
        if re.fullmatch(r"[\w-]{1,32}", name)
        and Path(path).is_absolute()
        and Path(path).is_file()
        and Path(path).suffix == ".py"
    }


def fingerprint(name):
    return hashlib.sha256(registry()[name].read_bytes()).hexdigest()


def validate(decision, options):
    if not isinstance(decision, dict) or set(decision) - {"option_id", "response"}:
        raise ValueError("Invalid fields")
    choice = decision["option_id"]
    option = next((o for o in options if o.option_id == choice), None)
    if not option:
        raise ValueError("Not a legal choice")
    response = decision.get("response", {})
    if not isinstance(response, dict):
        raise ValueError("Expected response object")
    if option.action_type == "talk":
        speech = response.get("speech")
        if set(response) != {"speech"} or not isinstance(speech, str) or not speech.strip() or len(speech) > 2000:
            raise ValueError("Expected non-empty speech")
    elif response:
        raise ValueError("Unexpected response")
    return choice, response


class LocalPlanner:
    def __init__(self, name, seed, expected):
        path = registry()[name]
        source = path.read_bytes()
        if not expected or hashlib.sha256(source).hexdigest() != expected:
            raise ValueError("Agent revision changed")
        module = types.ModuleType("arena_agent")
        module.__file__ = str(path)
        exec(compile(source, str(path), "exec"), module.__dict__)
        self.agent = module.Agent()
        self.failed = False

    def next_step(self, request, context):
        from backend.agent_harness import ActionSelection
        from backend.agent_harness import HarnessStep

        try:
            options = [asdict(o) for o in request.action_space.options]
            decision = self.agent.decide(deepcopy(request.information_state.observation), options)
            choice, response = validate(decision, request.action_space.options)
            return HarnessStep.select_action(ActionSelection(choice, response, metadata={"simulated": True}))
        except Exception:
            self.failed = True
            raise
