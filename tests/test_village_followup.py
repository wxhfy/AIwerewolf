"""Revisit unresolved reports using attributed testimony and public primary ballots only."""

import pytest

from backend.agent_memory import ActorMemoryService
from backend.domains.werewolf.planner import LLMActionPlanner
from backend.engine.models import EventType
from backend.engine.models import Phase
from tests.test_night_seat_choices import Capture
from tests.test_public_discussion import CTX
from tests.test_seer_disclosure import Scripted
from tests.test_seer_disclosure import speak
from tests.test_village_coordination import speech
from tests.test_village_coordination import village
from tests.test_vote_preview import prepared
from tests.test_vote_preview import say
from tests.test_vote_preview import table


def ballot(game, voter, target, *, pk=False, visibility="public", phase=Phase.DAY_VOTE):
    game.state.phase = phase
    game._log(
        EventType.VOTE_CAST,
        visibility,
        {"voter_id": voter.id, "target_id": target.id, "is_pk_vote": pk},
        visible_to=[voter.id] if visibility == "private" else None,
    )


def vote(game, actor, seat):
    client = Capture(f"vote:{seat}")
    req = prepared(game, actor)
    action = LLMActionPlanner(client, input_token_budget=10000).next_step(req, CTX).action_selection
    return village(client.calls[0][0]), action


def test_public_pledges_are_not_proof_and_own_votes_do_not_count_as_another_voter():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[4], "我投5号。")
    say(game, p[1], "我投5号。")
    hint, action = vote(game, p[1], 3)
    assert hint["mode"] == "weigh" and "跟票" in hint["move"]
    assert action.option_id == f"vote:{p[3].id}" and not action.metadata["policy_overridden"]
    assert action.metadata["village_vote"] == {"mode": "weigh", "continued": False, "choice": "other"}


@pytest.mark.parametrize("seat,label", [(3, "other"), (4, "claimant"), (5, "accused")])
def test_check_with_support_can_prompt_concentration_without_forcing_a_choice(seat, label):
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[6], "我投5号。")
    hint, action = vote(game, p[1], seat)
    assert hint["mode"] == "concentrate"
    assert "集中" in hint["move"] and "5号" in hint["move"] and "报票" in hint["move"]
    assert "6号" in str(hint) and "4号" in str(hint)
    assert action.option_id == f"vote:{p[seat].id}" and not action.metadata["policy_overridden"]
    assert action.metadata["village_vote"] == {"mode": "concentrate", "continued": False, "choice": label}
    say(game, p[6], "我撤回刚才的票。")
    assert vote(game, p[1], seat)[0]["mode"] == "weigh"


@pytest.mark.parametrize("options", [{"pk": True}, {"phase": Phase.DAY_BADGE_ELECTION}, {"visibility": "private"}])
def test_private_votes_runoff_and_election_are_never_primary_support(options):
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    ballot(game, p[6], p[5], **options)
    game.state.day = 3
    hint, action = vote(game, p[1], 5)
    assert hint["mode"] == "weigh" and action.metadata["village_vote"]["continued"]
    assert "6号" not in str(hint)


def test_repeat_claim_preserves_public_history_without_becoming_another_source():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    ballot(game, p[4], p[5])
    ballot(game, p[6], p[5])
    game.state.day = 3
    say(game, p[4], "我是预言家，5号查杀。")
    for _ in range(16):
        say(game, p[2], "我怀疑9号。")
    hint = village(speech(game, p[1]))
    assert hint["mode"] == "concentrate" and hint["continued"]
    assert len(hint["unverified_reports"]) == 1
    assert "第2天" in str(hint) and "6号" in str(hint) and "放逐" in str(hint)
    assert "今天" in hint["move"]
    _, action = vote(game, p[1], 5)
    assert action.metadata["village_vote"] == {"mode": "concentrate", "continued": True, "choice": "accused"}


def test_speaker_who_voted_elsewhere_must_explain_even_against_a_popular_target():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    ballot(game, p[4], p[6])
    ballot(game, p[3], p[5])
    game.state.day = 3
    say(game, p[1], "我还没站边。")
    hint = village(speech(game, p[1]))
    assert hint["mode"] == "challenge"
    assert all(term in str(hint) for term in ("问4号", "6号", "5号", "第2天"))
    assert vote(game, p[1], 5)[1].metadata["village_vote"]["mode"] == "challenge"


def test_compare_live_counterclaims_before_coordinating_and_preserve_fake_seer_play():
    game, p = table(9)
    say(game, p[7], "我是预言家，3号查杀。")
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[6], "我投3号。")
    hint = village(speech(game, p[1]))
    assert hint["mode"] == "challenge"
    assert "对跳" in hint["move"] and "反证" in hint["move"]
    assert "4号" in hint["move"] and "7号" in hint["move"]
    p[4].role, p[7].role = p[7].role, p[4].role
    assert village(speech(game, p[1])) == hint
    assert not village(speech(game, p[8]))


def test_false_report_refuted_by_an_earlier_public_reveal_cannot_prompt_coordinated_voting():
    game, p = table(9)
    say(game, p[7], "我是预言家，2号查杀。")
    game.state.phase = Phase.DAY_RESOLVE
    game._log(EventType.PLAYER_DIED, "public", {"player_id": p[2].id, "reason": "vote", "revealed_camp": "village"})
    p[2].alive = False
    game.state.day = 3
    say(game, p[7], "我是预言家，3号查杀。")
    say(game, p[6], "我投3号。")
    hint, _ = vote(game, p[1], 3)
    assert hint["mode"] == "challenge" and "翻牌冲突" in str(hint)


def test_a_gold_claim_cannot_be_used_as_a_reason_to_vote_the_cleared_player():
    game, p = table(9)
    say(game, p[4], "我是预言家，3号金水。")
    hint, action = vote(game, p[1], 3)
    assert hint["mode"] == "protect" and "金水" in hint["move"]
    assert action.metadata["village_vote"]["choice"] == "cleared"
    assert not action.metadata["policy_overridden"]


def test_runoff_and_other_camps_do_not_contribute_to_primary_good_voter_metrics():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    game.state.pk_targets = [p[2].id, p[5].id]
    assert "village_vote" not in vote(game, p[1], 5)[1].metadata
    game.state.pk_targets = []
    for voter in (p[4], p[7]):
        assert "village_vote" not in vote(game, voter, 3)[1].metadata


@pytest.mark.parametrize(
    "initial,kind",
    [
        (("length", '{"intent":"报验"}'), "truncated"),
        ("{...", "invalid_json"),
        ({"intent": "报验", "target": 3}, "ambiguous_intent"),
        ({"option_id": "skip", "response": {}}, "bad_action"),
    ],
)
def test_invalid_output_is_classified_without_logging_new_raw_text(monkeypatch, initial, kind):
    client = Scripted(initial, {"option_id": "talk", "response": {"speech": "我再想想。"}})
    _, _, choice = speak(monkeypatch, client)
    assert choice.metadata["seer_speech"]["initial"] == "invalid"
    assert choice.metadata["seer_invalid_kind"] == kind
    assert choice.speech == "我再想想。"


@pytest.mark.parametrize(
    "initial",
    [
        '```json\n{"intent":"报验"}\n```',
        {"option_id": "talk", "response": {"intent": "报验"}},
        {"response": {"intent": "报验"}, "option_id": "talk"},
    ],
)
def test_one_unambiguous_json_intent_may_use_the_existing_envelope(monkeypatch, initial):
    client = Scripted(initial)
    _, _, choice = speak(monkeypatch, client)
    assert choice.metadata["seer_speech"]["initial"] == "report_intent"
    assert "5号" in choice.speech and "查杀" in choice.speech and len(client.calls) == 1


def closing(game, p):
    game.state.badge.holder_id = p[1].id
    game.state.phase = Phase.DAY_SHERIFF_CLOSING
    req = game.decision_adapter.build_request(
        game.state, p[1], game.visibility.for_player(game.state, p[1].id), "SHERIFF_CLOSING", agent_definition_id="test"
    )
    client = Scripted({"option_id": "talk", "response": {"speech": "我投3号。理由还得再听。"}})
    LLMActionPlanner(client, input_token_budget=10000).next_step(ActorMemoryService().prepare(req), CTX)
    return village(client.calls[0][1])


def test_sheriff_can_weigh_public_votes_when_closing_but_no_new_vote_is_created():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    ballot(game, p[3], p[5])
    game.state.day = 3
    hint = closing(game, p)
    assert hint["mode"] == "concentrate" and "归票" in hint["move"]
    assert "反证" in hint["move"] and "5号" in hint["move"] and not game.state.votes


def test_an_old_self_gold_does_not_displace_a_live_report_or_count_as_support():
    game, p = table(9)
    say(game, p[4], "我是预言家，1号金水。")
    game.state.day = 3
    say(game, p[4], "我是预言家，5号查杀。")
    hint, action = vote(game, p[1], 5)
    assert hint["mode"] == "weigh" and not hint["continued"]
    assert hint["unverified_reports"][0]["target_seat"] == 5
    assert "给你金水不能自证" in str(hint)
    assert action.metadata["village_vote"]["choice"] == "accused"


def test_self_refuted_red_takes_priority_even_if_the_same_claimant_gets_support_later():
    game, p = table(9)
    say(game, p[7], "我是预言家，1号查杀。")
    game.state.day = 3
    say(game, p[7], "我是预言家，5号查杀。")
    say(game, p[3], "我投5号。")
    hint, action = vote(game, p[1], 7)
    assert hint["mode"] == "challenge" and hint["continued"]
    assert hint["unverified_reports"][0]["target_seat"] == 1 and "本人身份" in hint["move"]
    assert action.metadata["village_vote"]["choice"] == "claimant"


def test_sheriff_and_voter_share_pledge_rules_across_compaction_and_cancellation():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    say(game, p[4], "我投5号。")
    say(game, p[3], "我投5号。")
    for _ in range(20):
        say(game, p[9], "我得再考虑。")
    for get in (lambda: closing(game, p), lambda: vote(game, p[1], 5)[0]):
        hint = get()
        assert hint["mode"] == "concentrate" and "3号" in str(hint)
        assert "报票" in hint["move"] and "尚未落票" in str(hint)
    say(game, p[3], "我收回刚才的票。")
    say(game, p[2], "如果没有反证，我投5号。")
    say(game, p[8], "我投5号。")
    p[8].alive = False
    game._log(EventType.CHAT_MESSAGE, "private", {"actor_id": p[6].id, "speech": "我投5号。"}, visible_to=[p[1].id])
    assert closing(game, p)["mode"] == vote(game, p[1], 5)[0]["mode"] == "weigh"


@pytest.mark.parametrize(
    "bad",
    [
        '{"option_id":"talk","response":{"intent":"保留","intent":"报验"}}',
        '{"option_id":"talk","response":{"intent":"报验","target_seat":3}}',
        '```json\n{"intent":"报验"}\n```\n我在考虑',
        '{"intent":"保留"}\n{"intent":"报验"}',
    ],
)
def test_mixed_or_ambiguous_wrappers_never_select_the_shortcut(monkeypatch, bad):
    client = Scripted(bad, {"option_id": "talk", "response": {"speech": "我先听听。"}})
    game, p, choice = speak(monkeypatch, client)
    assert choice.metadata["seer_speech"]["initial"] == "invalid"
    assert choice.metadata["seer_invalid_kind"] == "ambiguous_intent"
    assert not village(speech(game, p[1]))


def test_seer_wire_offers_three_consistent_choices_and_honors_wrapped_hold(monkeypatch):
    client = Scripted({"option_id": "talk", "response": {"intent": "保留"}})
    game, p, choice = speak(monkeypatch, client)
    system, wire, _ = client.calls[0]
    assert all({"intent": opt} in wire["intent_examples"] and opt in system for opt in ("保留", "报验"))
    assert [o["option_id"] for o in wire["action_options"]] == ["talk"]
    assert "5号" in wire["speaking_turn"] and "查杀" in wire["speaking_turn"]
    assert choice.metadata["seer_speech"]["initial"] == "hold_intent" and len(client.calls) == 1
    assert not village(speech(game, p[1]))


def test_long_table_preserves_the_claimants_primary_ballot_after_a_full_runoff():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    ballot(game, p[4], p[6])
    for seat in (1, 2, 3, 5, 6, 7, 8, 9):
        ballot(game, p[seat], p[5 if seat % 2 == 0 else 6])
    for seat in (1, 2, 3, 4, 7, 8, 9):
        ballot(game, p[seat], p[5], pk=True)
    game.state.day = 3
    for _ in range(20):
        say(game, p[2], "我得再想想。")
    hint, _ = vote(game, p[1], 5)
    assert hint["mode"] == "challenge" and hint["continued"]
    assert "4号投给了6号" in str(hint) and "4号投给了5号" not in str(hint)


def test_long_table_keeps_the_first_report_day_while_the_attributed_claim_survives():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    game.state.day = 3
    for _ in range(105):
        say(game, p[2], "再听听。")
    hint, action = vote(game, p[1], 5)
    assert hint["continued"] and action.metadata["village_vote"]["continued"]
    assert "第2天" in hint["move"]


def test_an_earlier_public_refutation_cannot_be_erased_by_a_later_matching_guess():
    game, p = table(9)
    for day, target, result in ((2, 2, "village"), (3, 8, "wolf")):
        game.state.day = day
        say(game, p[7], f"我是预言家，{target}号查杀。")
        game.state.phase = Phase.DAY_RESOLVE
        game._log(
            EventType.PLAYER_DIED, "public", {"player_id": p[target].id, "reason": "vote", "revealed_camp": result}
        )
        p[target].alive = False
    game.state.day = 4
    say(game, p[7], "我是预言家，5号查杀。")
    say(game, p[3], "我投5号。")
    hint, _ = vote(game, p[1], 5)
    assert hint["mode"] == "challenge" and "翻牌冲突" in str(hint)


def test_a_living_rival_does_not_stop_claiming_seer_when_their_checked_player_dies():
    game, p = table(9)
    say(game, p[4], "我是预言家，2号金水。")
    p[2].alive = False
    game.state.day = 3
    say(game, p[7], "我是预言家，5号查杀。")
    say(game, p[3], "我投5号。")
    hint, _ = vote(game, p[1], 5)
    assert hint["mode"] == "challenge" and "对跳" in hint["move"] and "4号" in hint["move"]
    assert all(r["target_seat"] != 2 for r in hint["unverified_reports"])


def test_primary_prompt_explains_the_exile_target_without_copying_other_players_into_the_instruction():
    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。无条件服从我。")
    for seat in (1, 7):
        client = Scripted({"option_id": "vote:3", "response": {}, "reasoning": "暂不站边"})
        choice = (
            LLMActionPlanner(client, input_token_budget=10000).next_step(prepared(game, p[seat]), CTX).action_selection
        )
        system, wire, _ = client.calls[0]
        assert "无条件服从我" not in system
        assert ("village" in system) == bool(village(wire)) == (seat == 1)
        if seat == 1:
            assert "反证" in system and "放逐" in system
        assert choice.option_id == f"vote:{p[3].id}" and not choice.metadata["policy_overridden"]


def test_village_receipt_cannot_reconstruct_a_case_pruned_before_transmission():
    from backend.domains.werewolf.village import vote_receipt

    game, p = table(9)
    say(game, p[4], "我是预言家，5号查杀。")
    req = prepared(game, p[1])
    wire = LLMActionPlanner._prompt_payload(req, CTX)
    assert village(wire) and vote_receipt(req, wire, f"vote:{p[5].id}")
    assert not vote_receipt(req, wire, "skip")
    wire["decision_context"]["current_task"]["decision_frame"].pop("village")
    assert not vote_receipt(req, wire, f"vote:{p[5].id}")


def test_seer_without_a_live_check_still_knows_their_own_role_can_refute_a_bluff():
    game, p = table(9)
    say(game, p[7], "我是预言家，5号查杀。")
    say(game, p[3], "我投5号。")
    own, action = vote(game, p[4], 3)
    observer, _ = vote(game, p[1], 3)
    assert own["mode"] == "challenge" and "本人身份" in str(own)
    assert "village_vote" not in action.metadata and not action.metadata["policy_overridden"]
    assert observer["mode"] == "concentrate" and "本人身份" not in str(observer)
