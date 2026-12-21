"""One presentation contract for engine events and persisted spectator projections."""

from collections.abc import Iterable

NOTICES = {
    "sheriff": ("badge", "当选警长"),
    "quiet_night": ("news", "昨夜是平安夜"),
    "tie": ("news", "票数相同，进入加赛发言"),
    "tie_again": ("news", "再次平票，今天无人出局"),
    "idiot": ("reveal", "白痴翻牌，失去投票权"),
    "exile": ("news", "得票最高，请留遗言"),
}


def project_timeline(source: Iterable[dict], seats: dict[str, int], viewer: int | None = None) -> list[dict]:
    """Keep only visible board actions. Display ordinals are independent of durable SSE cursors."""
    events = []
    for event in source:
        recipients = event.get("visible_to") or []
        private = event.get("visibility") == "private"
        if private and viewer and str(viewer) not in recipients:
            continue
        data = event["payload"]
        phase, kind = event["phase"], event["type"]
        text = ""
        actor = target = None
        if kind == "PHASE_CHANGED" and phase in {"NIGHT_START", "DAY_START"}:
            kind = "night" if phase == "NIGHT_START" else "day"
        elif kind == "CHAT_MESSAGE":
            kind, actor, text = "speech", data["actor_id"], data["speech"]
        elif kind == "VOTE_CAST":
            kind, actor, target = "vote", data["voter_id"], data["target_id"]
            text = "选警长" if data.get("badge_election") else "加赛" if data.get("is_pk_vote") else "放逐"
        elif kind == "PLAYER_DIED":
            kind, target = "death", data["player_id"]
            camp = data.get("revealed_camp")
            text = ("被放逐，属于狼队" if camp == "wolf" else "被放逐，属于好人阵营") if camp else "出局"
        elif kind == "NIGHT_ACTION" and private:
            kind, actor, target = "skill", data["actor_id"], data.get("target_id")
            text = {
                "guard": "守护",
                "witch_save": "使用解药救下",
                "witch_poison": "使用毒药",
                "attack": "提议夜袭",
                "skip": "保留药剂",
            }.get(data["action_type"])
            if not text:
                continue
        elif kind == "PRIVATE_INFO" and data.get("kind") == "seer_result":
            kind, target = "check", data["target_id"]
            actor = recipients[0] if recipients else None
            text = "狼人" if data["is_wolf"] else "好人"
        elif (
            kind == "PRIVATE_INFO"
            and private
            and data.get("kind") in {"plot", "assign", "intent", "bluff", "gold", "cover"}
        ):
            kind, actor, target, text = "whisper", data["actor_id"], data["target_id"], data["speech"]
        elif kind == "PRIVATE_INFO" and data.get("kind") == "wolf_attack_tally":
            kind, target, text = "skill", data["target_id"], "狼队决定夜袭"
        elif kind == "HUNTER_SHOT":
            kind, actor, target, text = "skill", data["hunter_id"], data["target_id"], "发动猎人技能"
        elif kind == "WHITE_WOLF_KING_BOOM":
            kind, actor, target, text = "skill", data["boom_player_id"], data["target_id"], "自爆带走"
        elif kind == "SYSTEM_MESSAGE":
            if "from_id" in data:
                kind, actor, target = "badge", data["from_id"], data["to_id"]
                text = "移交警徽" if target else "撕毁警徽"
            elif data.get("notice") in NOTICES:
                kind, text = NOTICES[data["notice"]]
                target = data.get("player_id")
            else:
                continue
        elif kind == "GAME_END":
            kind, text = "end", data["reason"]
        else:
            continue
        events.append(
            {
                "seq": len(events) + 1,
                "day": event["day"],
                "phase": phase,
                "kind": kind,
                "actor": seats.get(str(actor)) if actor else None,
                "target": seats.get(str(target)) if target else None,
                "text": text,
                "private": private,
                **(
                    {"pledge": seats[str(data["target_id"])]}
                    if kind == "speech" and data.get("kind") == "pledge"
                    else {}
                ),
                **(
                    {"retort": seats[str(data["target_id"])]}
                    if kind == "speech" and data.get("kind") == "retort"
                    else {}
                ),
                **(
                    {"hearing": data["kind"][8:]}
                    if kind == "speech" and data.get("kind") in {"hearing_question", "hearing_cite", "hearing_reply"}
                    else {}
                ),
                **(
                    {"addressed": seats[str(data["target_id"])]}
                    if kind == "speech" and data.get("kind") in {"question", "hearing_question"}
                    else {}
                ),
                **({"reference": data["reference"]} if kind == "speech" and data.get("kind") == "hearing_cite" else {}),
                **({"order": data["kind"]} if kind == "whisper" else {}),
                **({"weight": data.get("vote_weight", 1)} if kind == "vote" else {}),
            }
        )
    return events


def model_table(snapshot: dict) -> dict:
    """Render an already visibility-filtered snapshot. No private state is loaded here."""
    players = sorted(snapshot["players"], key=lambda p: p["seat"])
    seats = {str(p["id"]): p["seat"] for p in players}
    events = snapshot.get("events") or []
    seq = snapshot.get("seq", 0)
    return {
        "id": snapshot["id"],
        "seq": seq,
        "revision": seq,
        "event_count": len(events),
        "human": None,
        "prompt": None,
        "winner": snapshot.get("winner"),
        "players": [
            {
                "seat": p["seat"],
                "name": p["name"],
                "known": bool(p.get("role")),
                **({"role": p["role"]} if p.get("role") else {}),
            }
            for p in players
        ],
        "events": project_timeline(events, seats),
    }
