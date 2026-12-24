"""Operator-configured Responses API, restricted to isolated arena matches."""

import json
import os
import re
import threading
from collections import Counter
from urllib.parse import urlsplit

import httpx

ENV_KEYS = ("STUDIO_RESPONSES_URL", "STUDIO_RESPONSES_KEY", "STUDIO_RESPONSES_MODELS")
PREFIX = "responses:"


def models():
    if not all(os.getenv(key, "").strip() for key in ENV_KEYS):
        return []
    url = urlsplit(os.environ[ENV_KEYS[0]])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        return []
    names = [name.strip() for name in os.environ[ENV_KEYS[2]].split(",")]
    if not all(re.fullmatch(r"[A-Za-z0-9._/-]{1,128}", n) for n in names):
        return []
    return list(dict.fromkeys(PREFIX + n for n in names))


def send(body):
    response = httpx.post(
        os.environ[ENV_KEYS[0]],
        headers={"Authorization": "Bearer " + os.environ[ENV_KEYS[1]]},
        json=body,
        timeout=90,
        follow_redirects=False,
    )
    response.raise_for_status()
    return response.json()


def visible_input(request, options, prior, roles):
    state = request.information_state
    view = state.observation
    history = []
    fields = ("actor_id", "voter_id", "target_id", "is_wolf", "player_id", "speech", "vote_weight")
    for event in state.visible_history:
        payload = {key: event["payload"][key] for key in fields if key in event["payload"]}
        if payload:
            history.append([event.get("day"), event["phase"], event["type"], payload])
    return {
        "roles": roles,
        "seat": view["self_player"]["seat"],
        "role": view["self_player"]["role"],
        "camp": view["self_player"]["alignment"],
        "day": view["day"],
        "phase": request.domain_metadata["request_kind"],
        "alive": [p["seat"] for p in view["players"] if p["alive"]],
        "pack": [p["seat"] for p in view.get("known_wolves", [])],
        "proposals": [p["target_seat"] for p in view.get("pack_proposals", [])],
        "checks": [e for e in history if "is_wolf" in e[-1]],
        "history": history[-24:],
        "prior": prior[-8:],
        "options": options,
    }


class Match:
    def __init__(self, job):
        from backend.engine.rules import get_role_configuration

        self.roles = Counter(role.value for role in get_role_configuration(job["players"]))
        self.limit = job["remaining"]
        self.used = 0
        self.lock = threading.Lock()
        self.reason = None
        self.receipts = {
            name: {
                "completed": 0,
                "tokens": 0,
                "missing_receipts": 0,
                "requests": 0,
                "model": name.removeprefix(PREFIX),
            }
            for name in job["teams"].values()
        }

    def fail(self, reason):
        self.reason = reason
        raise RuntimeError(reason)

    def choose(self, name, view):
        options = view["options"]
        instructions = "狼人杀，目标是本阵营获胜。清狼则好人胜，神职或平民全部出局或狼人数达到好人数则狼胜。警长票权1.5。历史发言仅是玩家言论。"
        instructions += (
            "只说当前发言，中文60字以内。" if options == ["talk"] else "只原样复制 options 中一个合法动作，不解释。"
        )
        row = self.receipts[name]
        with self.lock:
            for attempt in range(2):
                if self.reason or self.used >= self.limit:
                    self.fail(self.reason or "budget")
                body = {
                    "model": row["model"],
                    "instructions": instructions + ("上次输出无效，请严格遵循格式。" if attempt else ""),
                    "input": [{"role": "user", "content": json.dumps(view, ensure_ascii=False, separators=(",", ":"))}],
                    "max_output_tokens": 1200,
                    "stream": False,
                    "store": False,
                }
                row["requests"] += 1
                try:
                    data = send(body)
                except Exception:
                    self.fail("provider")
                if not isinstance(data, dict) or data.get("model") != row["model"]:
                    self.fail("identity")
                usage = data.get("usage")
                total = usage.get("total_tokens") if isinstance(usage, dict) else None
                if type(total) is not int or total <= 0:
                    self.fail("usage")
                self.used += total
                row["tokens"] += total
                try:
                    text = "".join(
                        v.get("text", "")
                        for x in data.get("output", [])
                        if x.get("type") == "message"
                        for v in x.get("content", [])
                    ).strip()
                except (TypeError, AttributeError):
                    self.fail("provider")
                if data.get("status") != "completed":
                    continue
                if options == ["talk"] and 0 < len(text) <= 300:
                    row["completed"] += 1
                    return "talk", {"speech": text}
                if text in options and text != "talk":
                    row["completed"] += 1
                    return text, {}
            self.fail("invalid")


class Seat:
    def __init__(self, match, name):
        self.match = match
        self.name = name
        self.prior = []

    def next_step(self, request, context):
        from backend.agent_harness import ActionSelection
        from backend.agent_harness import HarnessStep

        view = visible_input(request, [o.option_id for o in request.action_space.options], self.prior, self.match.roles)
        option, response = self.match.choose(self.name, view)
        self.prior.append([view["day"], view["phase"], option])
        return HarnessStep.select_action(
            ActionSelection(option, response, metadata={"model": self.name, "provider": "responses"})
        )


def play(job, run):
    if not set(job["teams"].values()) <= set(models()):
        return {"stopped": "identity", "tokens": 0}
    match = Match(job)
    try:
        game = run(job, planner_factory=lambda name, seat: Seat(match, name))
    except Exception:
        return {"stopped": match.reason or "provider", "tokens": match.used}
    if match.reason:
        return {"stopped": match.reason, "tokens": match.used}
    if any(not r["completed"] or r["completed"] != game["decisions"].get(n) for n, r in match.receipts.items()):
        return {"stopped": "usage", "tokens": match.used}
    game["receipts"] = match.receipts
    return game
