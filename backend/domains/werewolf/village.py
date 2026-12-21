"""Optional daytime coordination, scoped to one actor's legal information."""

from __future__ import annotations

from typing import Any

from backend.agent_harness.contracts import DecisionRequest

_PHASES = {
    "werewolf.talk": "DAY_SPEECH",
    "werewolf.sheriff_closing": "DAY_SHERIFF_CLOSING",
    "werewolf.vote": "DAY_VOTE",
}


def village_coordination(request: DecisionRequest, facts: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep a direct check separate from public testimony, including a convincing bluff."""
    kind = request.decision_point.kind
    info = request.information_state
    obs = info.observation
    if (
        kind not in _PHASES
        or obs.get("phase") != _PHASES[kind]
        or request.domain_metadata.get("alignment") != "village"
    ):
        return {}
    actor = request.actor.actor_id
    seats = {
        p["id"]: p["seat"]
        for p in obs.get("players", [])
        if p.get("id") and p.get("alive") and type(p.get("seat")) is int
    }
    if actor not in seats:
        return {}
    voting = kind == "werewolf.vote"
    legal = {o.parameters.get("target_id") for o in request.action_space.options} if voting else set(seats)
    if request.domain_metadata.get("role") == "Seer":
        checks = [
            fact
            for fact in facts
            if fact.get("kind") == "seer_result"
            and fact.get("target_id") in seats
            and fact["target_id"] != actor
            and fact["target_id"] in legal
            and type(fact.get("day")) is int
            and 0 < fact["day"] <= obs.get("day", 0)
            and fact.get("result") in {"wolf", "not_wolf"}
        ]
        if checks:
            best = max(checks, key=lambda c: (c["result"] == "wolf", c["day"]))
            return {
                "own_check": {
                    "night": best["day"],
                    "target_seat": seats[best["target_id"]],
                    "result": "查杀" if best["result"] == "wolf" else "金水",
                },
                "move": (
                    "先核对亲验，仍在场的查杀最值得集中；金水应保护。再比较改票风险，自主选择。"
                    if voting
                    else "你可保留身份，也可亮明预言家。活查杀优先考虑公开。若报验，先说我是预言家、"
                    "第几夜验了几号、查杀或金水，再说你的理由或希望大家核实什么。别编造查验。"
                ),
            }

    memory = (info.private_memory or ({},))[0]
    reports = []
    for item in memory.get("public_seer_reports", ()):
        speaker, target = item["speaker_id"], item["target_id"]
        if speaker not in seats or speaker == actor or target not in seats:
            continue
        if voting and target not in legal and not (target == actor and speaker in legal):
            continue
        report = {
            "seq": item["seq"],
            "speaker_seat": seats[speaker],
            "target_seat": seats[target],
            "claim": "查杀" if item["value"] == "wolf" else "金水",
        }
        if item.get("prior_reveal"):
            report["prior_reveal"] = (
                "先前报验与公开翻牌一致" if item["prior_reveal"] == "report_supported" else "先前报验与公开翻牌冲突"
            )
            report["reveal_seq"] = item["reveal_seq"]
        if item["conflict"]:
            report["caution"] = "同一目标报验前后矛盾"
        elif target == actor and item["value"] == "wolf":
            report["caution"] = "与本人身份冲突"
        elif target == actor:
            report["caution"] = "给你金水不能自证"
        reports.append(report)
    if not reports:
        return {}
    reports.sort(key=lambda r: ("caution" in r, r["claim"] == "查杀", r["seq"]), reverse=True)
    # Keep one report per claimant first. Repetition cannot crowd out a competing account.
    representatives = {r["speaker_seat"]: r for r in reversed(reports)}
    selected = [r for r in reports if representatives[r["speaker_seat"]] is r]
    selected.extend(r for r in reports if representatives[r["speaker_seat"]] is not r)
    reports = selected[:3]
    contested = len(representatives) > 1
    move = "有对跳，比较双方报验顺序、理由和明票。" if contested else ""
    if voting or kind == "werewolf.sheriff_closing":
        if any(r["target_seat"] == seats[actor] for r in reports):
            move += "被查杀时用本人身份辨伪，不可自投。"
        move += "报验可能是悍跳。先核对矛盾和独立证据，查杀可信才考虑集中，证据不足可另投。"
    else:
        first = reports[0]
        speaker, target = first["speaker_seat"], first["target_seat"]
        courage = (request.agent_profile.get("persona") or {}).get("courage")
        if first.get("caution"):
            move += f"问{speaker}号，核实报验的时间和对象。给你金水也不能证明他是真预言家。"
        elif courage == "bold" and first["claim"] == "查杀":
            move += f"可直接问{target}号，有哪条公开记录能反驳{speaker}号的查杀？只核实一个疑点。"
        else:
            move += f"可问{speaker}号，为什么选{target}号查验？找一条独立线索核实，别把报验当事实。"
    return {"unverified_reports": reports, "move": move}
