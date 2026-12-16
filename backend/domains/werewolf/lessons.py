"""Closed vocabulary for cross-match advice. Never carry a player's transcript forward."""

from __future__ import annotations

_DIALOGUE_ADVICE = {
    "challenge": "质问时点明一位玩家的公开说法或票型，并提出一个可以核实的问题。",
    "reply": "先回应对方追问的具体发言或票型，再说明坚持原判断还是修正判断及理由。",
}


def advice_for(phase: str, role: str, action: str, *, dialogue_mode: str = "") -> str:
    wolf = role in {"Werewolf", "WhiteWolfKing"}
    if phase == "DAY_BADGE_ELECTION" and action == "vote":
        return "比较候选人公开承诺和可验证的归票计划，考虑警徽的额外票权。"
    if phase in {"DAY_VOTE", "DAY_PK_VOTE"} and action == "vote":
        if wolf:
            return "权衡队友的票型与自己公开的立场，避免无理由改票。"
        return "核对目标的发言和前轮票型，分清被指控和已被查验。"
    if phase in {
        "DAY_SPEECH",
        "DAY_PK_SPEECH",
        "DAY_BADGE_SPEECH",
        "DAY_LAST_WORDS",
        "DAY_SHERIFF_CLOSING",
    } and action in {"talk", "speech"}:
        if phase != "DAY_LAST_WORDS" and dialogue_mode in _DIALOGUE_ADVICE:
            return _DIALOGUE_ADVICE[dialogue_mode]
        return "先说明一条可以核对的公开事实，再解释怀疑对象和改变判断的条件。"
    # The same whitelist governs extraction and recall, including legacy rows.
    if wolf and phase == "NIGHT_WOLF_ACTION" and action == "attack":
        return "对照狼队提议和可选目标，评估对方的归票影响力。"
    return {
        ("NIGHT_GUARD_ACTION", "Guard", "guard"): "先排除上一晚守护的对象，结合公开线索判断谁最可能遇袭。",
        ("NIGHT_SEER_ACTION", "Seer", "divine"): "优先查验结果能区分不同推理路径、且尚未验过的对象。",
        ("NIGHT_WITCH_ACTION", "Witch", "witch_save"): "使用解药前，核对当晚提示、剩余药物和自救限制。",
        ("NIGHT_WITCH_ACTION", "Witch", "witch_poison"): "用毒前交叉核对公开发言和票型，留意误伤好人的代价。",
        ("HUNTER_SHOOT", "Hunter", "shoot"): "发动技能前，核对自己出局的原因和当前仍可选择的目标。",
    }.get((phase, role, action), "")
