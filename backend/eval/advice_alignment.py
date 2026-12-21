"""只核对冻结建议和已执行行为是否一致，不将同向行为当作建议带来的改变。"""

from __future__ import annotations

from collections import Counter

from backend.domains.werewolf.decision_adapter import pack_proposals
from backend.domains.werewolf.lessons import advice_for
from backend.domains.werewolf.pledges import vote_pledge
from backend.engine.models import EventType
from backend.eval.dialogue_quality import dialogue_learning_block
from backend.eval.dialogue_quality import score_public_dialogue
from backend.eval.dialogue_summary import DISCUSSION_PHASES
from backend.eval.duel import BASELINE
from backend.eval.post_game import build_scoring_inputs
from backend.eval.provenance import decision_source

_CHECKS = ("checked_vote", "fresh_divine", "kept_pledge", "pack_consensus", "direct_reply")
_GROUPS = ("baseline", "prompted", "trimmed", "not_offered")
_OUTCOMES = (
    "aligned",
    "contrary",
    "no_choice",
    "overridden",
    "repaired",
    "rewritten",
    "fallback",
    "non_model",
    "unverified",
)


def prior_checks(row, view, events, before):
    """验证私验记录完整、只给本人且发生在决策之前。空列表和缺失不能混用。"""
    if not isinstance(view.get("private_events"), list):
        return None
    checks = [
        e.to_dict()
        for e in events
        if e.type == EventType.PRIVATE_INFO
        and e.visibility == "private"
        and e.visible_to == [row.player_id]
        and 0 < e.seq < before
        and e.payload.get("kind") == "seer_result"
    ]
    shown = [
        item
        for item in view["private_events"]
        if item["type"] == "PRIVATE_INFO" and item["payload"].get("kind") == "seer_result"
    ]
    if shown != checks or any(
        type(item["payload"].get("is_wolf")) is not bool or not item["payload"].get("target_id") for item in checks
    ):
        return None
    return [item["payload"] for item in checks]


def _pledge(row, view, events, before):
    def own(event):
        return (
            event["type"] == "CHAT_MESSAGE"
            and event["visibility"] == "public"
            and event["day"] == row.day
            and event["phase"] in {"DAY_SPEECH", "DAY_SHERIFF_CLOSING"}
            and event["payload"].get("actor_id") == row.player_id
        )

    shown = [item for item in view.get("public_events") or () if own(item)]
    public = (e.to_dict() for e in events if e.type == EventType.CHAT_MESSAGE and 0 < e.seq < before)
    expected = [e for e in public if own(e)]
    if shown != expected:
        return None, False
    seat = None
    for event in shown:
        payload = event["payload"]
        if payload.get("agent_fallback") or payload.get("agent_speech_rewritten"):
            return None, False
        seat = vote_pledge(payload["speech"], previous=seat)
    return seat, True


def _pack_leader(row, view, events, before, legal):
    def current(event):
        return (
            event["day"] == row.day
            and event["phase"] == row.phase
            and event["type"] == "NIGHT_ACTION"
            and event["payload"].get("kind") == "wolf_attack_vote"
        )

    if not all(isinstance(view.get(k), list) for k in ("private_events", "known_wolves", "players")):
        return None, False
    shown = [item for item in view["private_events"] if current(item)]
    private = (
        e.to_dict()
        for e in events
        if 0 < e.seq < before and e.visibility == "private" and row.player_id in e.visible_to
    )
    if shown != [e for e in private if current(e)]:
        return None, False
    proposals = pack_proposals(row.player_id, row.day, row.phase, view["known_wolves"], view["players"], shown, legal)
    if len(proposals) != len(shown):
        return None, False
    leaders = Counter(item["target_seat"] for item in proposals).most_common(2)
    if not leaders or (len(leaders) == 2 and leaders[0][1] == leaders[1][1]):
        return None, True
    return leaders[0][0], True


def excluded_decision(row, scored, model):
    flags = row.metadata
    source = decision_source(row.provider, flags)
    reason = scored.get("learning_block_reason", "")
    if row.fallback_used or reason == "fallback" or source == "fallback":
        return "fallback"
    if source != "model" or row.model_name != model:
        return "non_model"
    if reason == "policy_overridden" or flags.get("policy_overridden"):
        return "overridden"
    if reason.startswith("speech_") or flags.get("speech_rewritten") or flags.get("speech_repetition_repaired"):
        return "rewritten"
    if flags.get("repair_used") or flags.get("syntax_recovered"):
        return "repaired"
    if reason or not scored.get("evidence_event_ids"):
        return "unverified"
    return ""


def alignment_basis(check, row, scored, events):
    """Return agreement and the set of outcomes supporting this proxy, using only prior evidence."""
    view = scored["observation"]
    event = events[scored["evidence_event_ids"][0]]
    if check == "report_wolf":
        from backend.agent_memory.speech import SpeechInterpreter
        from backend.agent_memory.speech import is_seer_report

        checks = prior_checks(row, view, events.values(), event.seq)
        if checks is None:
            return "unverified", None
        players = view.get("players", [])
        alive = {p["id"] for p in players if p.get("alive") is True}
        targets = alive & {c["target_id"] for c in checks if c["is_wolf"]}
        if not targets:
            return "no_choice", None
        claims = (
            SpeechInterpreter()
            .interpret(
                event_id=event.id,
                event_seq=event.seq,
                speaker_id=row.player_id,
                speech=scored["raw_text"],
                players=players,
                existing_claims=[],
            )
            .claims
        )
        released = any(is_seer_report(c) and c.value == "wolf" and c.target_id in targets for c in claims)
        return ("aligned" if released else "contrary"), {"aligned"}
    if check == "direct_reply":
        if any(e.get("seq", 0) >= event.seq for e in view.get("public_events") or []):
            return "unverified", None
        dialogue = score_public_dialogue(scored)
        if not dialogue or dialogue["mode"] != "reply":
            return "no_choice", None
        direct = dialogue["direct_answer"] and not dialogue_learning_block(scored, dialogue)
        return ("aligned" if direct else "contrary"), {"aligned"}

    legal = {p["id"]: p.get("seat") for p in view.get("legal_targets") or [] if p.get("alive") is True}
    if event.payload.get("badge_election") or scored["target_id"] not in legal:
        return "unverified", None
    if check in {"kept_pledge", "pack_consensus"}:
        if check == "pack_consensus":
            if (
                event.visibility != "private"
                or row.player_id not in event.visible_to
                or event.payload.get("kind") != "wolf_attack_vote"
            ):
                return "unverified", None
            seat, verified = _pack_leader(row, view, events.values(), event.seq, legal)
        else:
            if event.payload.get("is_pk_vote"):
                return "no_choice", None
            seat, verified = _pledge(row, view, events.values(), event.seq)
        if not verified or None in legal.values():
            return "unverified", None
        choices = {pid for pid, number in legal.items() if number == seat}
    else:
        if check == "fresh_divine" and (event.visibility != "private" or event.visible_to != [row.player_id]):
            return "unverified", None
        checks = prior_checks(row, view, events.values(), event.seq)
        if checks is None:
            return "unverified", None
        if check == "checked_vote":
            choices = legal.keys() & {c["target_id"] for c in checks if c["is_wolf"]}
        else:
            choices = legal.keys() - {c["target_id"] for c in checks}
    # 首夜无人验过、加赛只剩查杀等情况没有第二种行为，不能计为采纳。
    if not choices or len(choices) == len(legal):
        return "no_choice", None
    return ("aligned" if scored["target_id"] in choices else "contrary"), choices


def alignment_check(scored):
    role, phase = scored["player_role"], scored["phase"]
    if phase == "DAY_VOTE" and scored["action_type"] == "vote":
        if role == "Seer":
            return "checked_vote"
        if role in {"Werewolf", "WhiteWolfKing"}:
            return "kept_pledge"
    if phase == "NIGHT_WOLF_ACTION" and role in {"Werewolf", "WhiteWolfKing"} and scored["action_type"] == "attack":
        return "pack_consensus"
    if phase == "NIGHT_SEER_ACTION" and role == "Seer" and scored["action_type"] == "divine":
        return "fresh_divine"
    if phase in DISCUSSION_PHASES and scored["action_type"] in {"talk", "speech"}:
        return "direct_reply"
    return None


def _counts():
    return {key: {group: Counter(dict.fromkeys(_OUTCOMES, 0)) for group in _GROUPS} for key in _CHECKS}


def _rates(counts):
    for rows in counts.values():
        for row in rows.values():
            eligible = row["aligned"] + row["contrary"]
            row["eligible"] = eligible
            row["alignment_rate"] = round(row["aligned"] / eligible, 4) if eligible else None
    return counts


def advice_alignment(state, model, tips):
    events = {event.id: event for event in state.events}
    counts = _counts()
    rows = state.decision_records
    for row, scored in zip(rows, build_scoring_inputs(rows, state), strict=True):
        check = alignment_check(scored)
        if not check:
            continue
        role = scored["player_role"]
        values = tips.get(role, {}).get(row.phase, [])
        expected = advice_for(row.phase, role, scored["action_type"], dialogue_mode="reply")
        delivered = (row.metadata.get("context_budget") or {}).get("cross_episode_tips_in_prompt", 0)
        if expected not in values:
            group = "not_offered"
        elif row.metadata.get("strategy_version") == BASELINE:
            group = "baseline"
        elif delivered == len(values):
            group = "prompted"
        else:
            group = "trimmed"
        result = excluded_decision(row, scored, model) or alignment_basis(check, row, scored, events)[0]
        counts[check][group][result] += 1
    return _rates(counts)


def summarize_alignment(games):
    counts = _counts()
    for game in games:
        for key, groups in game["advice_alignment"].items():
            for group, row in groups.items():
                counts[key][group].update({k: row.get(k, 0) for k in _OUTCOMES})
    return _rates(counts)
