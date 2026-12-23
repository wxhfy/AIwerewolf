"""Post-game controlled replays. Keep the original decision surface in memory for one game only."""

from __future__ import annotations

import json
from collections import Counter
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import replace
from math import comb

from backend.agent_harness import DecisionRequest
from backend.agent_harness import PlannerContext
from backend.agent_harness.response import response_truncated
from backend.agent_harness.validation import resolve_action
from backend.domains.werewolf.lessons import advice_for
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.eval.advice_alignment import alignment_basis
from backend.eval.advice_alignment import alignment_check
from backend.eval.advice_alignment import excluded_decision
from backend.eval.post_game import build_scoring_inputs
from backend.eval.provenance import intervention_reason


@dataclass(frozen=True)
class _Frame:
    request: DecisionRequest
    context: PlannerContext
    messages: list
    params: dict
    truncated: bool


def vote_scene(request, decision_context, *, receipt=None):
    """Classify only the decision frame that survives the prompt budget."""
    if (request.information_state.observation.get("vote_rules") or {}).get("is_pk_vote"):
        return "runoff"
    if request.domain_metadata.get("alignment") == "wolf":
        return "pack"
    case = decision_context["current_task"]["decision_frame"].get("village") or {}
    if case.get("own_check"):
        return "own_check"
    if case.get("unverified_reports") and case.get("mode", (receipt or {}).get("mode")) == "challenge":
        return "disputed"
    reports = case.get("unverified_reports")
    if reports:
        return "red" if reports[0]["claim"] == "查杀" else "gold"
    return "first_open" if request.domain_metadata["day"] == 1 else "later_open"


class _Recorder(LLMActionPlanner):
    """Observe the final initial call after token pruning, skill loading and seat aliasing."""

    def __init__(self, planner, replay_client):
        super().__init__(planner.client, temperature=planner.temperature, input_token_budget=planner.input_token_budget)
        self.replay_client = replay_client
        self.frames = {}
        self.contexts = {}
        self.paused = set()
        self.screened = {}

    def _prompt_payload(self, request, context, **kwargs):
        payload = super()._prompt_payload(request, context, **kwargs)
        if self.paused and request.decision_point.kind == "werewolf.vote":
            evidence = payload["decision_context"]
            scene = vote_scene(request, evidence)
            if scene in self.paused and evidence["external_knowledge"]:
                self.screened[request.request_id] = scene
                # Recalculate the normal prompt budget and receipt with no advice.
                return super()._prompt_payload(replace(request, knowledge_context=()), context, **kwargs)
        return payload

    def next_step(self, request, context):
        self.contexts[request.request_id] = context
        try:
            return super().next_step(request, context)
        finally:
            del self.contexts[request.request_id]

    def _chat(self, messages, *, request, stage, **params):
        result = super()._chat(messages, request=request, stage=stage, **params)
        if stage == "initial" and request.knowledge_context:
            key = request.request_id
            # A second initial call makes attribution to the executed action ambiguous.
            self.frames[key] = (
                None
                if key in self.frames
                else _Frame(
                    deepcopy(request),
                    deepcopy(self.contexts[key]),
                    deepcopy(messages),
                    deepcopy(params),
                    response_truncated(result),
                )
            )
        return result


def record_candidates(runtime, candidates, wrap_client):
    """Install before attaching the official observer. Replays use separate call receipts."""
    recorders = {}
    for actor in candidates:
        harness = runtime.harnesses[actor]
        recorder = _Recorder(harness.planner, wrap_client(harness.planner.client))
        harness.planner = recorders[actor] = recorder
    return recorders


def _without_advice(messages, values, version):
    """Mask only the exact frozen bundle. Leave all other evidence and budgets untouched."""
    prefix = "AIWEREWOLF_HARNESS_DECISION\n"
    if len(messages) != 2 or not messages[1]["content"].startswith(prefix):
        return None
    payload = json.loads(messages[1]["content"][len(prefix) :])
    context = payload["decision_context"]
    entries = context.get("external_knowledge") or []
    if len(entries) != 1 or entries[0].get("source") != "track_c" or entries[0].get("version") != version:
        return None
    if not values or entries[0].get("content") != values:
        return None
    context["external_knowledge"] = []
    content = prefix + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    texts = [text for section in values.values() for text in section] if isinstance(values, dict) else values
    if any(tip in content or tip in messages[0]["content"] for tip in texts):
        return None
    return [dict(messages[0]), dict(messages[1], content=content)]


class _ReplayPlanner(LLMActionPlanner):
    """Same parser and role policies, one initial call and no corrective calls or engine writes."""

    def __init__(self, recorder, frame, messages):
        super().__init__(
            recorder.replay_client, temperature=recorder.temperature, input_token_budget=recorder.input_token_budget
        )
        self.frame, self.messages = frame, messages
        self.issue = ""
        self.called = False

    def _chat(self, messages, *, request, stage, **params):
        if stage != "initial" or self.called:
            self.issue = self.issue or ("speech_rewrite" if stage == "speech_rewrite" else "repair")
            raise ValueError("No correction calls allowed in a shadow arm")
        # The clock runs again while constructing the payload. Use the exact initial deadline.
        params["remaining_ms"] = self.frame.params["remaining_ms"]
        if messages != self.frame.messages or params != self.frame.params:
            self.issue = "prompt_mismatch"
            raise ValueError("Shadow context changed")
        self.called = True
        result = super()._chat(deepcopy(self.messages), request=request, stage=stage, **params)
        if response_truncated(result):
            self.issue = "truncated"
        return result

    def choose(self):
        request = deepcopy(self.frame.request)
        selection = self.next_step(request, deepcopy(self.frame.context)).action_selection
        if not selection or not self.called:
            self.issue = self.issue or "missing"
            return None
        flags = selection.metadata
        if flags.get("repair_used") or flags.get("syntax_recovered"):
            self.issue = self.issue or "repair"
        self.issue = self.issue or intervention_reason(flags)
        if self.issue:
            return None
        return resolve_action(request, selection)


@dataclass(frozen=True)
class _Opportunity:
    check: str
    role: str
    original: str
    aligned: set | None
    recorder: _Recorder
    frame: _Frame
    masked: list
    row: object
    scored: dict


_RELEASE = {
    "一旦查到狼人，应在下一轮白天发言中尽快把查杀转化为公共归票压力。",
    "Once you have a wolf result, convert it into public vote pressure in the next day speech.",
}


def _eligible(row, scored, events, recorders, model, tips, patch=None):
    recorder = recorders.get(row.player_id)
    role = scored["player_role"]
    values = patch if patch is not None else tips.get(role, {}).get(row.phase, [])
    if not recorder or not values:
        return None, ""
    if row.metadata.get("harness_request_id") in recorder.screened:
        return None, "screened"
    check = alignment_check(scored)
    is_vote = row.phase == "DAY_VOTE" and scored["action_type"] == "vote"
    if not check and not is_vote:
        return None, "unsupported"
    advice = advice_for(row.phase, role, scored["action_type"], dialogue_mode="reply")
    if patch is not None:
        # 版本补丁按整包送达。只对能精确识别意图的规则判定方向，不从任意文字推断。
        rules = {text for section in patch.values() for text in section}
        if role == "Seer" and row.phase == "DAY_SPEECH" and check == "direct_reply" and rules & _RELEASE:
            check = "report_wolf"
        elif (
            check == "checked_vote"
            and "When you have a confirmed wolf result, vote to eliminate that wolf. Do not split votes onto unconfirmed targets."
            in rules
        ):
            pass
        elif not advice or advice not in rules:
            return None, "unsupported"
        if row.metadata.get("strategy_patch_in_prompt") is not True:
            return None, "trimmed"
    else:
        if advice not in values:
            return None, "unsupported"
        if (row.metadata.get("context_budget") or {}).get("cross_episode_tips_in_prompt") != len(values):
            return None, "trimmed"
    if reason := excluded_decision(row, scored, model):
        return None, reason
    frame = recorder.frames.get(row.metadata.get("harness_request_id"))
    if not frame or frame.request.actor.actor_id != row.player_id:
        return None, "missing"
    if frame.truncated:
        return None, "truncated"
    masked = _without_advice(frame.messages, values, row.metadata.get("strategy_version"))
    if not masked:
        return None, "prompt_mismatch"
    options = frame.request.action_space.options
    metadata = frame.request.domain_metadata
    if (
        metadata.get("phase") != row.phase
        or metadata.get("day") != row.day
        or metadata.get("role") != role
        or metadata.get("strategy_version") != row.metadata.get("strategy_version")
        or row.metadata.get("candidate_actions") != [{"option_id": o.option_id, **o.parameters} for o in options]
        or not any(
            o.option_id == row.metadata.get("harness_option_id")
            and o.action_type == scored["action_type"]
            and o.parameters.get("target_id", "") == scored["target_id"]
            for o in options
        )
    ):
        return None, "unverified"
    if check not in {"direct_reply", "report_wolf"}:
        legal = {p["id"] for p in scored["observation"].get("legal_targets", ()) if p.get("alive") is True}
        if (
            scored["target_id"] not in legal
            or legal != {o.parameters.get("target_id") for o in options}
            or events[scored["evidence_event_ids"][0]].payload.get("badge_election")
        ):
            return None, "unverified"
        if len(legal) < 2:
            return None, "no_choice"
    outcome, aligned = alignment_basis(check, row, scored, events) if check else ("no_choice", None)
    if is_vote and outcome == "no_choice":
        # A public vote may change, but generic advice doesn't identify a unique correct target.
        check = "vote_change"
    elif outcome not in {"aligned", "contrary"}:
        return None, outcome
    original = outcome if check in {"direct_reply", "report_wolf"} else scored["target_id"]
    return _Opportunity(check, role, original, aligned, recorder, frame, masked, row, scored), ""


def _sample(eligible, limit):
    # Rank by opportunity type and role coverage, never by the actual target or the winner.
    by_role = Counter()
    pool = list(eligible)
    for _ in range(min(limit, len(pool))):
        index = min(
            range(len(pool)),
            key=lambda i: (
                pool[i].check == "direct_reply",
                by_role[pool[i].role],
                pool[i].check == "vote_change",
                i,
            ),
        )
        item = pool.pop(index)
        by_role[item.role] += 1
        yield item


def compare_actions(original, shown, hidden, repeat, *, aligned):
    """Measure natural instability before interpreting a change in the suggested direction."""
    stable = original == shown and hidden == repeat
    directional = stable and aligned is not None
    return Counter(
        complete=1,
        changed=int(shown != hidden),
        control_changed=int(hidden != repeat),
        replay_changed=int(shown != original),
        stable=int(stable),
        stable_changed=int(stable and shown != hidden),
        directional=int(directional),
        towards=int(directional and shown in aligned and hidden not in aligned),
        away=int(directional and shown not in aligned and hidden in aligned),
    )


def _probe(item, events, offset, issues, on_vote):
    answers = {}
    counts = Counter(selected=1)
    for i in range(3):
        arm = ("shown", "hidden", "repeat")[(offset + i) % 3]
        planner = _ReplayPlanner(item.recorder, item.frame, item.frame.messages if arm == "shown" else item.masked)
        action = planner.choose()
        counts["calls"] += int(planner.called)
        if not action:
            issues[arm][planner.issue] += 1
            continue
        if item.check in {"direct_reply", "report_wolf"}:
            # Different words alone are not a changed action. Re-score the same open question.
            scored = dict(item.scored, raw_text=action.response["speech"])
            answer, _ = alignment_basis(item.check, item.row, scored, events)
            if answer not in {"aligned", "contrary"}:
                issues[arm]["unverified"] += 1
                continue
            answers[arm] = answer
        else:
            answers[arm] = action.parameters["target_id"]
    effect = None
    if len(answers) == 3:
        counts.update(compare_actions(item.original, **answers, aligned=item.aligned))
        if counts["stable_changed"] and item.scored["action_type"] == "vote":
            vote = events[item.scored["evidence_event_ids"][0]]
            effect = on_vote(item.row, vote, answers["hidden"])
    return counts, effect


_FIELDS = (
    "opportunities",
    "selected",
    "calls",
    "complete",
    "changed",
    "control_changed",
    "replay_changed",
    "stable",
    "stable_changed",
    "directional",
    "towards",
    "away",
)


def _rates(counts):
    result = {key: counts[key] for key in _FIELDS}
    for numerator, denominator in (
        ("changed", "complete"),
        ("control_changed", "complete"),
        ("replay_changed", "complete"),
        ("stable_changed", "stable"),
        ("towards", "directional"),
        ("away", "directional"),
    ):
        key = numerator.replace("changed", "change")
        result[key + "_rate"] = round(counts[numerator] / counts[denominator], 4) if counts[denominator] else None
    return result


def _report(by_check, by_role, excluded, issues):
    totals, reasons = Counter(), Counter()
    for counts in issues.values():
        reasons.update(counts)
    for counts in by_check.values():
        totals.update(counts)
    return {
        "totals": _rates(totals),
        "by_check": {key: _rates(counts) for key, counts in by_check.items()},
        "by_role": {key: _rates(counts) for key, counts in by_role.items()},
        "excluded": dict(excluded),
        "arm_issues": dict(reasons),
        "issues_by_arm": {arm: dict(counts) for arm, counts in issues.items()},
    }


def shadow_game(state, recorders, model, tips, limit, seed, *, on_vote, patch=None):
    events = {event.id: event for event in state.events}
    rows = state.decision_records
    eligible = []
    excluded, issues = Counter(), defaultdict(Counter)
    by_check, by_role = defaultdict(Counter), defaultdict(Counter)
    for row, scored in zip(rows, build_scoring_inputs(rows, state), strict=True):
        expected_model = (
            recorders[row.player_id].client.model if patch is not None and row.player_id in recorders else model
        )
        item, reason = _eligible(row, scored, events, recorders, expected_model, tips, patch)
        if reason:
            excluded[reason] += 1
        if item:
            eligible.append(item)
            by_check[item.check]["opportunities"] += 1
            by_role[item.role]["opportunities"] += 1
    contexts = defaultdict(Counter)
    keys = {}
    if patch is None:
        for item in eligible:
            if item.scored["action_type"] == "vote":
                payload = json.loads(item.masked[1]["content"].partition("\n")[2])
                scene = vote_scene(
                    item.frame.request, payload["decision_context"], receipt=item.row.metadata.get("village_vote")
                )
                keys[item.row.id] = (item.role, scene)
                contexts[item.role, scene]["opportunities"] += 1
    for index, item in enumerate(_sample(eligible, limit)):
        counts, effect = _probe(item, events, seed + index, issues, on_vote)
        if key := keys.get(item.row.id):
            contexts[key].update(counts)
            if effect:
                contexts[key].update(effect)
        by_check[item.check].update(counts)
        by_role[item.role].update(counts)
    report = _report(by_check, by_role, excluded, issues)
    if patch is None:
        report["vote_contexts"] = [
            {"role": role, "scene": scene, **{k: counts[k] for k in (*_FIELDS, *VOTE_EFFECTS)}}
            for (role, scene), counts in sorted(contexts.items())
        ]
    return report


VOTE_EFFECTS = (
    "target_gain",
    "target_loss",
    "target_same",
    "favored_advice",
    "favored_control",
    "stable_favored_advice",
    "stable_favored_control",
    "unverified",
    "reaction_tested",
    "reaction_sensitive",
)


def summarize_shadows(reports):
    excluded, issues = Counter(), defaultdict(Counter)
    by_check, by_role = defaultdict(Counter), defaultdict(Counter)
    for report in reports:
        excluded.update(report["excluded"])
        for arm, counts in report["issues_by_arm"].items():
            issues[arm].update(counts)
        for source, dest in (("by_check", by_check), ("by_role", by_role)):
            for key, counts in report[source].items():
                dest[key].update({field: counts[field] for field in _FIELDS})
    totals = _report(by_check, by_role, excluded, issues)
    if all("vote_contexts" in report for report in reports):
        contexts = defaultdict(Counter)
        for report in reports:
            for row in report["vote_contexts"]:
                contexts[row["role"], row["scene"]].update({k: row[k] for k in (*_FIELDS, *VOTE_EFFECTS)})
        totals["vote_contexts"] = [
            {"role": role, "scene": scene, **counts} for (role, scene), counts in sorted(contexts.items())
        ]
    return totals


def evidence_count(row, key):
    value = row.get(key)
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid evidence count: {key}")
    return value


def checked_shadow_counts(row):
    n = Counter({k: evidence_count(row, k) for k in _FIELDS})
    if not (
        n["opportunities"] >= n["selected"] >= n["complete"] >= n["stable"] >= n["stable_changed"]
        and 3 * n["complete"] <= n["calls"] <= 3 * n["selected"]
        and n["towards"] + n["away"] <= min(n["stable_changed"], n["directional"])
        and n["directional"] <= n["stable"]
        and n["stable_changed"] <= n["changed"] <= n["stable_changed"] + n["complete"] - n["stable"]
        and max(n["control_changed"], n["replay_changed"])
        <= n["complete"] - n["stable"]
        <= n["control_changed"] + n["replay_changed"]
    ):
        raise ValueError("Inconsistent controlled replay counts")
    return n


def paired_sign_test(deltas):
    good = sum(value > 0 for value in deltas)
    bad = sum(value < 0 for value in deltas)
    n = good + bad
    p = min(1.0, 2 * sum(comb(n, k) for k in range(min(good, bad) + 1)) / 2**n)
    return {"positive_seeds": good, "negative_seeds": bad, "ties": len(deltas) - n, "paired_sign_p": p}
