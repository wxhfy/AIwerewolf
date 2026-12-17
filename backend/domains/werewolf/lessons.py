"""Closed vocabulary for cross-match advice. Never carry a player's transcript forward."""

from __future__ import annotations

AUDIT_ONLY = "audit-only"

_DIALOGUE_ADVICE = {
    "challenge": "先核对一位玩家的公开原话，指出具体分歧，只向他追问一条能核实的依据。",
    "reply": "先分清对方在问谁。被问到时先回答争议点，用原话或明票解释自己为何坚持或修正判断。",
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
        if phase == "DAY_LAST_WORDS":
            return "遗言只留一条能核对的线索，说明哪些是公开记录，哪些是推测。没有明票就不声称自己投过。"
        if dialogue_mode in _DIALOGUE_ADVICE:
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


def allowed_advice(phase: str, role: str, text: str) -> bool:
    """Use one closed vocabulary for promotion and recall, including legacy rows."""
    if not text:
        return False
    actions = ("vote", "talk", "attack", "guard", "divine", "witch_save", "witch_poison", "shoot")
    return any(text == advice_for(phase, role, action) for action in actions) or any(
        text == advice_for(phase, role, "talk", dialogue_mode=mode) for mode in _DIALOGUE_ADVICE
    )
