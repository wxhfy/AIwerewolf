"""只统计在当时视角可以验证且实际落地的建议行为。"""

from __future__ import annotations

import pytest

from backend.domains.werewolf.lessons import advice_for
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import Phase
from backend.engine.models import Role
from tests.test_track_c_learned import ballot  # noqa: F401


def _measure(state, key, group="prompted", *, tips=None):
    from backend.eval.advice_alignment import advice_alignment

    row = state.decision_records[0]
    role, phase = state.players[0].role.value, row.phase
    action = row.parsed_action["action_type"]
    if tips is None:
        tips = [advice_for(phase, role, action, dialogue_mode="reply")]
    report = advice_alignment(state, "test", {role: {phase: tips}})
    return report[key][group]


def _say(actor, text, seq=2):
    return GameEvent.create(
        seq=seq,
        day=1,
        phase=Phase.DAY_SPEECH,
        type=EventType.CHAT_MESSAGE,
        visibility="public",
        payload={"actor_id": actor, "speech": text},
    )


@pytest.mark.parametrize(
    "mutation, expected",
    [
        ("none", "aligned"),
        ("wrong_vote", "contrary"),
        ("mismatch", "unverified"),
        ("forged_check", "unverified"),
        ("forced_choice", "no_choice"),
        ("fallback", "fallback"),
        ("policy_overridden", "overridden"),
        ("repair_used", "repaired"),
        ("syntax_recovered", "repaired"),
        ("fake", "non_model"),
    ],
)
def test_checked_vote_excludes_nonchoices_and_interventions(ballot, mutation, expected):
    row = ballot.decision_records[0]
    vote = ballot.events[-1]
    if mutation != "wrong_vote":
        row.parsed_action["target_id"] = vote.payload["target_id"] = "wolf"
    if mutation == "mismatch":
        vote.payload["target_id"] = "other"
    elif mutation == "forged_check":
        row.observation["private_events"] = []
    elif mutation == "forced_choice":
        row.observation["legal_targets"].pop(0)
    elif mutation == "fallback":
        row.fallback_used = True
    elif mutation == "fake":
        row.provider = "fake"
    else:
        row.metadata[mutation] = True
    result = _measure(ballot, "checked_vote")
    assert result[expected] == 1
    assert result["eligible"] == int(expected in {"aligned", "contrary"})
    assert result["alignment_rate"] == {"aligned": 1, "contrary": 0}.get(expected)


def test_fresh_divine_counts_only_if_recheck_was_a_real_alternative(ballot):
    row = ballot.decision_records[0]
    row.request = "DIVINE"
    row.phase = "NIGHT_SEER_ACTION"
    row.parsed_action["action_type"] = "divine"
    row.day = 2
    event = GameEvent.create(
        seq=2,
        day=2,
        phase=Phase.NIGHT_SEER_ACTION,
        type=EventType.NIGHT_ACTION,
        visibility="private",
        visible_to=[row.player_id],
        payload={"actor_id": row.player_id, "action_type": "divine", "target_id": "other"},
    )
    ballot.events[-1] = event
    assert _measure(ballot, "fresh_divine")["aligned"] == 1
    event.visible_to.append("other")
    assert _measure(ballot, "fresh_divine")["unverified"] == 1
    event.visible_to.pop()
    row.parsed_action["target_id"] = event.payload["target_id"] = "wolf"
    assert _measure(ballot, "fresh_divine")["contrary"] == 1
    ballot.events.pop(0)
    row.observation["private_events"] = []
    assert _measure(ballot, "fresh_divine")["no_choice"] == 1


def test_pledge_must_be_public_personal_before_ballot_and_not_withdrawn(ballot):
    row = ballot.decision_records[0]
    ballot.players[0].role = Role.WEREWOLF
    ballot.events[-1].seq = 5
    for index, target in enumerate(row.observation["legal_targets"], 2):
        target["seat"] = index
    pledge = _say(row.player_id, "我投2号。")
    ballot.events.insert(1, pledge)
    row.observation["public_events"] = [pledge.to_dict()]
    assert _measure(ballot, "kept_pledge")["aligned"] == 1
    row.observation["public_events"] = []
    assert _measure(ballot, "kept_pledge")["unverified"] == 1
    retraction = _say(row.player_id, "我撤回刚才的报票。", seq=3)
    ballot.events.insert(2, retraction)
    row.observation["public_events"] = [pledge.to_dict(), retraction.to_dict()]
    assert _measure(ballot, "kept_pledge")["no_choice"] == 1
    ballot.events[-1].payload["is_pk_vote"] = True
    assert _measure(ballot, "kept_pledge")["no_choice"] == 1


def test_reply_proxy_requires_matching_tip_direct_question_and_unedited_answer(ballot):
    row = ballot.decision_records[0]
    actor = ballot.players[0]
    actor.seat = 1
    row.request = "TALK"
    row.phase = "DAY_SPEECH"
    question = _say("other", "1号，你为什么怀疑3号的查验？")
    answer = _say(row.player_id, "我坚持怀疑3号的查验，因为他两次报的结果不一致。", seq=3)
    ballot.events = [question, answer]
    row.observation.update(
        public_events=[question.to_dict()],
        players=[{"id": actor.id, "seat": 1}, {"id": "other", "seat": 2}],
    )
    row.parsed_action.update(action_type="talk", target_id=None, speech=answer.payload["speech"])
    assert _measure(ballot, "direct_reply")["aligned"] == 1
    assert _measure(ballot, "direct_reply", "not_offered", tips=[advice_for(row.phase, "Seer", "talk")])["aligned"] == 1
    row.metadata["speech_rewritten"] = True
    assert _measure(ballot, "direct_reply")["rewritten"] == 1
    row.metadata.clear()
    row.metadata.update(strategy_version="actor-v1")
    row.parsed_action["speech"] = answer.payload["speech"] = "我没有意见。"
    assert _measure(ballot, "direct_reply", "baseline")["contrary"] == 1
    row.observation["public_events"] = []
    ballot.events.pop(0)
    assert _measure(ballot, "direct_reply", "baseline")["no_choice"] == 1


def test_summary_pools_counts_not_percentages():
    from backend.eval.advice_alignment import summarize_alignment

    games = [{"advice_alignment": {"checked_vote": {"prompted": {"aligned": 1, "contrary": n}}}} for n in (0, 8)]
    result = summarize_alignment(games)
    assert result["checked_vote"]["prompted"]["alignment_rate"] == 0.2
    assert result["checked_vote"]["prompted"]["eligible"] == 10
    assert result["checked_vote"]["baseline"]["alignment_rate"] is None


@pytest.mark.parametrize(
    "change, outcome",
    [
        ("vote", "aligned"),
        ("split", "no_choice"),
        ("missing", "unverified"),
        ("later", "unverified"),
        ("wrong_kind", "unverified"),
        ("no_team", "unverified"),
    ],
)
def test_pack_follows_only_prior_teammate_suggestions_visible_here(ballot, change, outcome):
    actor = ballot.players[0]
    actor.role = Role.WEREWOLF
    row = ballot.decision_records[0]
    row.phase = "NIGHT_WOLF_ACTION"
    row.request = "WOLF_TEAM_VOTE"
    row.parsed_action.update(action_type="attack", target_id="other")

    def attack(actor_id, target, seq):
        return GameEvent.create(
            seq=seq,
            day=1,
            phase=Phase.NIGHT_WOLF_ACTION,
            type=EventType.NIGHT_ACTION,
            visibility="private",
            visible_to=[actor.id, "ally", "ally2"],
            payload={"actor_id": actor_id, "action_type": "attack", "target_id": target, "kind": "wolf_attack_vote"},
        )

    proposal = attack("ally", "other", 4 if change == "later" else 1)
    ballot.events = [proposal, attack(actor.id, "other", 3)]
    if change == "split":
        ballot.events.insert(1, attack("ally2", "wolf", 2))
    for seat, target in enumerate(row.observation["legal_targets"], 4):
        target["seat"] = seat
    row.observation.update(
        players=row.observation["legal_targets"],
        known_wolves=[{"id": a, "seat": i, "alive": True} for i, a in enumerate((actor.id, "ally", "ally2"), 1)],
        private_events=[] if change == "missing" else [e.to_dict() for e in ballot.events[:-1]],
    )
    if change == "wrong_kind":
        ballot.events[-1].payload.pop("kind")
    if change == "no_team":
        del row.observation["known_wolves"]
    assert _measure(ballot, "pack_consensus")[outcome] == 1


def test_edited_pledge_is_not_the_model_own_commitment(ballot):
    row = ballot.decision_records[0]
    ballot.players[0].role = Role.WEREWOLF
    ballot.events[-1].seq = 5
    for index, target in enumerate(row.observation["legal_targets"], 2):
        target["seat"] = index
    pledge = _say(row.player_id, "我投2号。")
    pledge.payload["agent_speech_rewritten"] = True
    ballot.events.insert(1, pledge)
    row.observation["public_events"] = [pledge.to_dict()]
    assert _measure(ballot, "kept_pledge")["unverified"] == 1
