"""Closed vocabulary for cross-match advice. Never carry a player's transcript forward."""

from __future__ import annotations


def advice_for(phase: str, role: str, action: str) -> str:
    wolf = role in {"Werewolf", "WhiteWolfKing"}
    if phase == "DAY_BADGE_ELECTION":
        return "比较候选人公开承诺和可验证的归票计划，考虑警徽的额外票权。"
    if phase in {"DAY_VOTE", "DAY_PK_VOTE"}:
        if wolf:
            return "权衡队友的票型与自己公开的立场，避免无理由改票。"
        return "核对目标的发言和前轮票型，分清被指控和已被查验。"
    if "SPEECH" in phase or phase in {"DAY_LAST_WORDS", "DAY_SHERIFF_CLOSING"}:
        return "先说明一条可以核对的公开事实，再解释怀疑对象和改变判断的条件。"
    return {
        "attack": "对照狼队提议和可选目标，评估对方的归票影响力。",
        "guard": "先排除上一晚守护的对象，结合公开线索判断谁最可能遇袭。",
        "divine": "优先查验结果能区分不同推理路径、且尚未验过的对象。",
        "witch_save": "使用解药前，核对当晚提示、剩余药物和自救限制。",
        "witch_poison": "用毒前交叉核对公开发言和票型，留意误伤好人的代价。",
        "shoot": "发动技能前，核对自己出局的原因和当前仍可选择的目标。",
    }.get(action, "")
