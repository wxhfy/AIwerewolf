"""Choose one public discussion move from a fixed mind, without changing votes or role knowledge."""

from __future__ import annotations

from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf.ballots import public_ballots

# Only public lines of inquiry. A turn should not disclose the speaker's actual role.
_CHECKS = {
    "Seer": "哪条公开线索能独立核实这个判断",
    "Witch": "还需要核实什么才肯排除误判",
    "Hunter": "要核实哪一点才会把票从首选挪开",
    "Guard": "对方若是好人，怎样核实另一种解释",
    "Werewolf": "准备找谁交叉核实这条线索",
}


def _recent_accuser(request: DecisionRequest, discussion: dict) -> tuple[int, str] | None:
    """Only revisit an on-screen exile ballot against us, never a badge endorsement."""
    observation = request.information_state.observation
    day = observation.get("day")
    if not day:
        return None
    visible = {b["seq"] for b in discussion["ballots"]}
    live = {p["id"]: p["seat"] for p in observation.get("players", []) if p.get("alive") and p.get("seat")}
    actor = request.actor.actor_id
    for event in sorted(public_ballots(request), key=lambda e: e.get("seq") or 0, reverse=True):
        if event.get("seq") not in visible or event.get("phase") != "DAY_VOTE" or event.get("day") != day - 1:
            continue
        vote = event["payload"]
        voter = vote.get("voter_id")
        if voter in live and voter != actor and vote.get("target_id") == actor:
            return live[voter], "放逐加赛票" if vote.get("is_pk_vote") else "放逐票"
    return None


def discussion_move(request: DecisionRequest, discussion: dict) -> str:
    """A soft speaking objective for a free turn. A pending defense always comes first."""
    if discussion.get("mentioned_by") or discussion.get("question_seq") or not discussion.get("speeches"):
        return ""
    mind = request.agent_profile.get("persona") or {}
    if mind.get("memory_bias") == "selective" and mind.get("self_protection") == "aggressive":
        accuser = _recent_accuser(request, discussion)
        if accuser:
            seat, kind = accuser
            return f"用“{seat}号，”开头。昨天{seat}号把{kind}投给了你。点名问{seat}号，那一票的理由今天还成立吗，别编动机或直接报复。"
    speaker = discussion["speeches"][-1]["speaker"]
    role = request.domain_metadata.get("role")
    if mind.get("courage") == "bold":
        return f"用“{speaker}，”开头。先亮自己最怀疑的人，有把握可说“我投X号。”再给一条依据。只问{speaker}一个问题：现在就落票，你投谁？"
    if mind.get("courage") == "cautious":
        check = _CHECKS.get(role, "想核实哪条公开发言再做决定")
        return f"用“{speaker}，”开头。先说你还不敢下结论，直接问{speaker}：{check}？问题里说清要核实的具体内容。"
    if mind.get("courage") == "calculated":
        return f"用“{speaker}，”开头。问{speaker}出现什么反例会推翻自己的判断，给对方解释的机会。"
    return ""
