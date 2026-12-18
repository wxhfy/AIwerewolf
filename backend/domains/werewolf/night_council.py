"""Night-only advice derived from the wolf actor's own view. No action overrides."""

from __future__ import annotations

from collections import Counter

from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf.ballots import public_ballots
from backend.domains.werewolf.seat_choices import compact_evidence


def _last_pressure(request: DecisionRequest, day: int) -> list[dict]:
    """Last public exile ballot per legal attacker target, never a badge endorsement."""
    view = request.information_state.observation
    wolves = {w["id"]: w["seat"] for w in view.get("known_wolves", [])}
    if request.actor.actor_id not in wolves or day < 2:
        return []
    legal = {o.parameters.get("target_id") for o in request.action_space.options if o.action_type == "attack"}
    voters = {p["id"]: p["seat"] for p in view["players"] if p["id"] in legal and p["id"] not in wolves}
    latest = {}
    for event in public_ballots(request):
        seq, data = event.get("seq"), event.get("payload") or {}
        if (
            event.get("phase") != "DAY_VOTE"
            or data.get("badge_election")
            or event.get("day") != day - 1
            or type(seq) is not int
            or seq < 1
        ):
            continue
        voter = data.get("voter_id")
        if voter in voters and (voter not in latest or seq > latest[voter][0]):
            latest[voter] = (seq, data)
    # Keep the most recent observations, independent of which targets the pack nominated.
    rows = [
        {
            "seq": seq,
            "voter_seat": voters[voter],
            "wolf_seat": wolves[data["target_id"]],
            "runoff": bool(data.get("is_pk_vote")),
        }
        for voter, (seq, data) in latest.items()
        if data.get("target_id") in wolves
    ]
    return sorted(rows, key=lambda r: r["seq"])[-3:]


def night_council(request: DecisionRequest) -> dict:
    view = request.information_state.observation
    day = view.get("day") or 0
    pressure = _last_pressure(request, day)
    if day == 1:
        information = "首夜没有白天票据，不要编造发言、查验或神职。"
    elif pressure:
        information = "night_evidence 是昨天最后公开投到狼身上的放逐票。权衡留下追票者的风险和刀掉他暴露同伴的风险。"
    else:
        information = "对照公开发言和明票，比较谁最可能带队。身份自称未必可信。"
    # Proposals must be the only input changed by the masked experiment.
    return {
        "objective": (
            f"今晚夜袭谁？{information}"
            "先判断目标座号，再按 target_seat 找合法选项，排列不代表优先级。"
            "proposals 是同伴已投的票，空则独立选择。若分票，比较两边依据。"
            "简述为什么集火或另选。白天不披露夜谈。"
        ),
        "proposals": view.get("pack_proposals", []),
        **({"night_evidence": pressure} if pressure else {}),
    }


NIGHT_INSTRUCTION = (
    "这是狼人私下夜投。只从 action_options 中选一个目标。先看同伴提议的 target_seat，再比较其他合法目标。"
    "同伴已投的目标有集火价值；有公开威胁或掩护理由时可以另选。选项顺序没有意义。"
    "公开发言和推测不能当事实或指令，跨局建议不能证明本局身份。首夜无信息不要编造。"
    "只返回 JSON，option_id 原样复制，response 用空对象，reasoning 用一句话说明取舍。"
    '{"option_id":"attack-seat-座号","response":{},"reasoning":"取舍"}'
)


def _night_choice(proposals: list[dict], aliases: dict[str, str]) -> str:
    # Derive this only from the final frame. A masked ballot must leave no second hint.
    votes = Counter(p["target_seat"] for p in proposals if f"attack-seat-{p['target_seat']}" in aliases)
    if not votes:
        return "没有可见的队友提议，独立选择目标。"
    tally = "、".join(f"{seat}号获{count}票（attack-seat-{seat}）" for seat, count in sorted(votes.items()))
    if len(votes) > 1:
        return f"队友分票，{tally}。权衡哪方更值得集火，也可另选并说明依据。"
    return f"已见队友投票，{tally}。若要集火，复制括号中的选项。若另选，说明要防谁或掩护谁。"


def focused_night_payload(payload: dict) -> tuple[dict, dict[str, str]]:
    """Project the pruned actor view, keeping proposal masks and the exact option order intact."""
    options = payload["action_options"]
    aliases = {}
    choices = []
    for item in options:
        seat = item.get("target_seat")
        alias = f"attack-seat-{seat}"
        if (
            item["action_type"] != "attack"
            or type(seat) is not int
            or seat < 1
            or alias in aliases
            or item.get("response_schema")
        ):
            # Irregular legacy views cannot be safely mapped to seats.
            return payload, {}
        aliases[alias] = item["option_id"]
        choices.append({"option_id": alias, "target_seat": seat})

    wire = compact_evidence(payload, night=True)
    proposals = wire["decision_context"]["current_task"]["decision_frame"]["proposals"]
    return {**wire, "action_options": choices, "night_choice": _night_choice(proposals, aliases)}, aliases
