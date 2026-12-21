"""本席投票前的条件试算。只接受公开视图和合法动作，不读主持人的选票。"""

from backend.agent_harness.contracts import ActionOption
from backend.domains.werewolf.pledges import vote_pledge
from backend.engine.visibility import PlayerView
from backend.engine.voting import top_targets
from backend.engine.voting import weighted_tally


def public_pledges(view: PlayerView) -> dict[str, str]:
    """The sheriff and primary voters hear the same live, revocable declarations."""
    seats = {p["id"]: p["seat"] for p in view.players if p.get("alive")}
    by_seat = {seat: pid for pid, seat in seats.items()}
    pledges = {}
    for event in view.public_events:
        if (
            event["visibility"] != "public"
            or event["day"] != view.day
            or event["type"] != "CHAT_MESSAGE"
            or event["phase"] not in {"DAY_SPEECH", "DAY_SHERIFF_CLOSING"}
        ):
            continue
        data = event["payload"]
        voter = data.get("actor_id")
        if voter not in seats or voter == view.player_id:
            continue
        seat = vote_pledge(data.get("speech") or "", previous=seats.get(pledges.get(voter)))
        if seat in by_seat and seat != seats[voter]:
            pledges[voter] = by_seat[seat]
        else:
            pledges.pop(voter, None)
    return pledges


def vote_preview(view: PlayerView, options: list[ActionOption]) -> dict | None:
    weights = view.day_vote_weights
    me = view.player_id
    if view.phase != "DAY_VOTE" or me not in weights or len(options) < 2:
        return None
    seats = {p["id"]: p["seat"] for p in view.players if p.get("alive")}
    targets = {o.parameters["target_id"] for o in options if o.action_type == "vote"}
    if len(targets) != len(options) or not targets <= seats.keys():
        return None
    by_seat = {seat: pid for pid, seat in seats.items()}
    if view.is_pk_vote:
        # 加赛只沿用首轮仍然合法的明票，台上答辩的候选人没有加赛投票权。
        assumed = {}
        for event in view.public_events:
            if event["visibility"] != "public" or event["day"] != view.day:
                continue
            data = event["payload"]
            if event["type"] != "VOTE_CAST" or event["phase"] != "DAY_VOTE" or data.get("is_pk_vote"):
                continue
            voter, target = data.get("voter_id"), data.get("target_id")
            if voter not in weights or voter == me:
                continue
            if target != voter and target in targets:
                assumed[voter] = target
            else:
                assumed.pop(voter, None)
    else:
        # 自己不能投自己，但别人可以投给我。
        assumed = {v: t for v, t in public_pledges(view).items() if v in weights and (t in targets or t == me)}
    if not assumed:
        return None
    pending = {v: weight for v, weight in weights.items() if v != me and v not in assumed}
    unknown = len(pending)
    remaining = sum(pending.values())
    candidates = targets if view.is_pk_vote else targets | {me}
    pack = {p["seat"] for p in view.known_wolves}
    cases = {}
    safe = []
    for target in sorted(targets, key=seats.get):
        tally = weighted_tally({**assumed, me: target}, weights.__getitem__)
        leaders = sorted(seats[p] for p in top_targets(tally))
        names = "、".join(map(str, leaders)) + "号"
        if unknown:
            result = names + ("暂时并列" if len(leaders) > 1 else "暂时领先")
            # 固定已报的票。每个追赶者最多拿到所有未知票减去自己不能投出的一票。
            if len(leaders) == 1:
                leader = by_seat[leaders[0]]
                if all(
                    tally.get(pid, 0) + remaining - pending.get(pid, 0) < tally[leader]
                    for pid in candidates
                    if pid != leader
                ):
                    result = names + "无法被追平"
        elif len(leaders) == 1:
            result = names + "最高"
            if pack:
                if leaders[0] in pack:
                    result += "（同伴单独最高）"
                else:
                    result += "（好人单独最高）"
                    if seats[target] not in pack:
                        safe.append(seats[target])
        else:
            result = "再次平票，无人出局" if view.is_pk_vote else names + "加赛"
        cases[str(seats[target])] = result
    return {
        "condition": "假设其他玩家沿用首轮明票" if view.is_pk_vote else "假设其他玩家兑现今日报票",
        "assumed": {str(seats[v]): seats[t] for v, t in assumed.items()},
        "unknown": unknown,
        "my_weight": weights[me],
        "cases": cases,
        **({"safe_target_seats": safe} if safe else {}),
        "note": (
            "按你投的座号比较结果。假设可能落空，未表态者未计入。"
            + (
                "safe_target_seats 列出在此假设下让好人单独最高、保住队友的投向。"
                if safe
                else "票多不能证明身份，先核对本人已知事实。"
            )
        ),
    }
