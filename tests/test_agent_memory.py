from __future__ import annotations

from uuid import uuid4

import pytest

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSpace
from backend.agent_harness import ActorRef
from backend.agent_harness import DecisionPoint
from backend.agent_harness import DecisionRequest
from backend.agent_harness import InformationState
from backend.agent_harness import MemoryScope
from backend.agent_harness.contracts import HarnessResult
from backend.agent_harness.contracts import ResolvedAction
from backend.agent_memory import ActorMemoryService
from backend.agent_memory import SqlActorMemoryRepository
from backend.agent_memory.models import ActorMemoryState
from backend.agent_memory.models import EpisodicMemory
from backend.agent_memory.reducer import CognitiveMemoryReducer
from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import Game
from backend.db.models import Player


def _event(seq: int, *, event_type: str = "CHAT_MESSAGE", visibility: str = "public", **payload):
    return {
        "id": f"event-{seq}",
        "seq": seq,
        "day": 1,
        "phase": "DAY_SPEECH",
        "type": event_type,
        "visibility": visibility,
        "payload": payload,
    }


def _request(*, actor_id: str = "P1", profile: dict | None = None, events=()) -> DecisionRequest:
    episode_id = "memory-test-game"
    return DecisionRequest(
        request_id=f"request-{uuid4().hex}",
        environment_id="werewolf",
        episode_id=episode_id,
        actor=ActorRef(actor_id=actor_id, agent_definition_id="werewolf:Villager:test"),
        decision_point=DecisionPoint(kind="werewolf.vote", sequence=20),
        information_state=InformationState(
            schema_id="werewolf.player-view",
            schema_version="1",
            observation={
                "day": 1,
                "phase": "DAY_VOTE",
                "self_player": {"id": actor_id, "name": "甲", "role": "Villager"},
                "players": [
                    {"id": actor_id, "name": "甲", "alive": True},
                    {"id": "P2", "name": "乙", "alive": True},
                    {"id": "P3", "name": "丙", "alive": True},
                ],
                "known_wolves": [],
                "observations": [],
                "legal_targets": [{"id": "P2", "name": "乙"}, {"id": "P3", "name": "丙"}],
            },
            visible_history=tuple(events),
        ),
        action_space=ActionSpace(
            options=(ActionOption(option_id="vote:P2", action_type="vote", parameters={"target_id": "P2"}),)
        ),
        memory_scope=MemoryScope(namespace="match", episode_id=episode_id, actor_id=actor_id),
        agent_profile={"persona": dict(profile or {})},
        domain_metadata={"role": "Villager", "day": 1, "phase": "DAY_VOTE"},
    )


def test_context_is_bounded_but_subjective_memory_keeps_older_events() -> None:
    events = tuple(_event(seq, actor_id="P2", actor_name="乙", speech=f"第 {seq} 条公开发言") for seq in range(1, 31))
    service = ActorMemoryService()
    prepared = service.prepare(
        _request(
            events=events,
            profile={"memory_bias": "selective", "logic_depth": "deep", "courage": "calculated"},
        )
    )
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    policy = prepared.information_state.private_memory[0]["memory_policy"]
    assert len(prepared.information_state.visible_history) == policy["raw_event_window"]
    assert len(prepared.information_state.visible_history) < len(events)
    assert len(state.episodic) == len(events)
    assert prepared.information_state.private_memory[0]["retrieved_episodes"]


def test_memory_retrieval_uses_recent_visible_speech_and_chinese_terms() -> None:
    reducer = CognitiveMemoryReducer()
    request = _request(
        events=(
            _event(
                20,
                actor_id="P2",
                actor_name="乙",
                speech="P2 之前承诺投票给 P3，今天却改票了",
            ),
        )
    )
    state = ActorMemoryState(episode_id=request.episode_id, actor_id=request.actor.actor_id, last_event_seq=20)
    state.episodic = [
        EpisodicMemory(
            memory_id="relevant",
            event_seq=12,
            day=1,
            phase="DAY_SPEECH",
            kind="chat_message",
            content="P2 之前承诺投票给 P3，今天却改票了",
            source="public",
            importance=0.55,
        ),
        EpisodicMemory(
            memory_id="unrelated",
            event_seq=12,
            day=1,
            phase="DAY_SPEECH",
            kind="chat_message",
            content="天气很好，大家聊了水果和旅行",
            source="public",
            importance=0.55,
        ),
    ]

    retrieved = reducer.retrieved(state, request)

    assert retrieved[0].memory_id == "relevant"


def test_recent_history_is_sorted_and_old_private_facts_remain_projected() -> None:
    seer_result = _event(
        1,
        event_type="PRIVATE_INFO",
        visibility="private",
        kind="seer_result",
        target_id="P2",
        target_name="P2",
        is_wolf=True,
    )
    public_events = tuple(
        _event(seq, actor_id="P3", actor_name="P3", speech=f"public statement {seq}") for seq in range(2, 32)
    )
    service = ActorMemoryService()
    prepared = service.prepare(_request(events=(*public_events, seer_result)))

    recent_sequences = [int(event["seq"]) for event in prepared.information_state.visible_history]
    assert recent_sequences == sorted(recent_sequences)
    assert 1 not in recent_sequences
    private_facts = prepared.information_state.private_memory[0]["confirmed_private_facts"]
    (check,) = [fact for fact in private_facts if fact["event_seq"] == 1]
    assert "divine result" in check["summary"]
    assert (check["target_id"], check["result"]) == ("P2", "wolf")


def test_personality_and_affect_generate_dynamic_memory_policy() -> None:
    service = ActorMemoryService()
    comprehensive = service.prepare(
        _request(
            actor_id="P1",
            profile={"memory_bias": "comprehensive", "logic_depth": "deep", "courage": "bold"},
            events=(_event(1, actor_id="P2", actor_name="乙", speech="观察发言"),),
        )
    )
    selective = service.prepare(
        _request(
            actor_id="P3",
            profile={"memory_bias": "selective", "logic_depth": "shallow", "courage": "cautious"},
            events=(_event(1, actor_id="P2", actor_name="乙", speech="观察发言"),),
        )
    )

    comprehensive_policy = comprehensive.information_state.private_memory[0]["memory_policy"]
    selective_policy = selective.information_state.private_memory[0]["memory_policy"]
    assert comprehensive_policy["raw_event_window"] != selective_policy["raw_event_window"]
    assert comprehensive_policy["retrieval_weights"] != selective_policy["retrieval_weights"]


def test_private_role_fact_only_changes_memory_when_present_in_actor_view() -> None:
    seer_result = _event(
        2,
        event_type="PRIVATE_INFO",
        visibility="private",
        kind="seer_result",
        target_id="P2",
        target_name="乙",
        is_wolf=True,
    )
    service = ActorMemoryService()
    service.prepare(_request(actor_id="P1", events=(seer_result,)))
    service.prepare(_request(actor_id="P3", events=()))

    seer_memory = service.get_state("memory-test-game", "P1")
    villager_memory = service.get_state("memory-test-game", "P3")
    assert seer_memory is not None and villager_memory is not None
    assert seer_memory.beliefs["P2"].wolf_probability > 0.9
    assert villager_memory.beliefs["P2"].wolf_probability == 0.5
    assert all("divine result" not in item.content for item in villager_memory.episodic)


def test_action_is_written_back_as_episodic_and_prospective_context() -> None:
    service = ActorMemoryService()
    request = _request(events=(_event(1, actor_id="P2", actor_name="乙", speech="我怀疑甲"),))
    prepared = service.prepare(request)
    action = ResolvedAction(
        option_id="vote:P2",
        action_type="vote",
        parameters={"target_id": "P2"},
        response={},
        reasoning="乙公开施压且证据不足",
        metadata={},
    )
    service.record_result(
        prepared,
        HarnessResult(status="completed", action=action, events=(), loaded_skills=(), tool_calls=0),
    )
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    assert state.last_action["target_id"] == "P2"
    assert state.episodic[-1].kind == "self_action"
    assert any("Previous action" in chunk for chunk in state.working_memory)


def test_sql_repository_round_trip() -> None:
    init_db()
    game_id = f"memory-db-{uuid4().hex}"
    player_id = f"player-{uuid4().hex}"
    with SessionLocal.begin() as db:
        db.add(Game(id=game_id, status="running"))
        db.add(Player(id=player_id, game_id=game_id, seat_no=1, name="甲", role="Villager"))

    repository = SqlActorMemoryRepository()
    service = ActorMemoryService(repository)
    request = _request(actor_id=player_id, events=(_event(1, actor_id="P2", actor_name="乙", speech="公开信息"),))
    request = DecisionRequest(
        **{
            **request.__dict__,
            "episode_id": game_id,
            "memory_scope": MemoryScope(namespace="match", episode_id=game_id, actor_id=player_id),
        }
    )
    prepared = service.prepare(request)
    service.record_result(
        prepared,
        HarnessResult(status="failed", action=None, events=(), loaded_skills=(), tool_calls=0, error="test"),
    )

    restored = ActorMemoryService(repository)
    restored.prepare(request)
    state = restored.get_state(game_id, player_id)
    assert state is not None
    assert state.last_event_seq == 1
    assert state.episodic[0].content.endswith("公开信息")


def test_speech_claims_build_evidence_graph_and_update_beliefs() -> None:
    service = ActorMemoryService()
    speech = _event(1, actor_id="P2", actor_name="P2", speech="I checked P3: P3 is wolf")
    prepared = service.prepare(_request(events=(speech,)))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    assert any(claim.kind == "check_claim" and claim.target_id == "P3" for claim in state.claims)
    assert any(edge.target_player_id == "P3" for edge in state.evidence_graph)
    assert state.beliefs["P3"].wolf_probability > 0.5
    assert prepared.information_state.private_memory[0]["recent_claims"]


def test_negated_wolf_claim_is_positive_evidence() -> None:
    service = ActorMemoryService()
    speech = _event(1, actor_id="P2", actor_name="P2", speech="I checked P3: P3 is not a wolf")

    service.prepare(_request(events=(speech,)))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    claim = next(item for item in state.claims if item.kind == "check_claim" and item.target_id == "P3")
    assert claim.value == "village"
    assert claim.polarity < 0
    assert state.beliefs["P3"].wolf_probability < 0.5


def test_broken_vote_commitment_is_recorded_as_contradiction() -> None:
    service = ActorMemoryService()
    events = (
        _event(1, actor_id="P2", actor_name="P2", speech="I will vote for P3"),
        dict(_event(2, event_type="VOTE_CAST", voter_id="P2", target_id="P1"), phase="DAY_VOTE"),
    )
    service.prepare(_request(events=events))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    assert any(claim.kind == "contradiction" and claim.speaker_id == "P2" for claim in state.claims)
    assert state.beliefs["P2"].wolf_probability > 0.5


def test_retraction_marks_previous_stance_without_creating_a_contradiction() -> None:
    service = ActorMemoryService()
    events = (
        _event(1, actor_id="P2", actor_name="P2", speech="I am suspicious of P3"),
        _event(2, actor_id="P2", actor_name="P2", speech="I retract what I said about P3"),
    )

    service.prepare(_request(events=events))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    stance = next(claim for claim in state.claims if claim.kind == "stance")
    assert stance.retracted is True
    assert any(claim.kind == "retraction" for claim in state.claims)


def test_fake_seer_accusation_is_extracted_as_suspicion() -> None:
    service = ActorMemoryService()
    speech = _event(1, actor_id="P2", actor_name="P2", speech="P3 is a fake seer and is lying")

    service.prepare(_request(events=(speech,)))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    assert any(claim.kind == "stance" and claim.target_id == "P3" and claim.polarity > 0 for claim in state.claims)


def test_self_role_claim_uses_the_self_claim_clause_not_an_earlier_role_reference() -> None:
    service = ActorMemoryService()
    speech = _event(1, actor_id="P2", actor_name="P2", speech="P3 claims seer, but I am a villager")

    service.prepare(_request(events=(speech,)))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    role_claim = next(claim for claim in state.claims if claim.kind == "role_claim")
    assert role_claim.speaker_id == "P2"
    assert role_claim.value == "Villager"


def test_english_as_role_phrasing_is_extracted_as_self_claim() -> None:
    service = ActorMemoryService()
    speech = _event(1, actor_id="P2", actor_name="P2", speech="As P2, the Seer, I checked P3 and P3 is wolf")

    service.prepare(_request(events=(speech,)))
    state = service.get_state("memory-test-game", "P1")

    assert state is not None
    assert any(claim.kind == "role_claim" and claim.value == "Seer" for claim in state.claims)


def test_actor_context_checkpoint_advances_incrementally() -> None:
    service = ActorMemoryService()
    first = service.prepare(
        _request(
            events=(
                _event(10, actor_id="P2", actor_name="P2", speech="first"),
                _event(20, actor_id="P3", actor_name="P3", speech="second"),
            )
        )
    )
    checkpoint = first.information_state.private_memory[0]["context_checkpoint"]
    assert checkpoint["visible_seq"] == 20
    assert checkpoint["delta_event_count"] == 2
    first_version = checkpoint["memory_version"]

    second = service.prepare(
        _request(
            events=(
                _event(10, actor_id="P2", actor_name="P2", speech="first"),
                _event(20, actor_id="P3", actor_name="P3", speech="second"),
                _event(35, actor_id="P2", actor_name="P2", speech="third"),
            )
        )
    )
    checkpoint = second.information_state.private_memory[0]["context_checkpoint"]
    assert checkpoint["visible_seq"] == 35
    assert checkpoint["delta_event_count"] == 1
    assert checkpoint["memory_version"] > first_version

    third = service.prepare(
        _request(
            events=(
                _event(10, actor_id="P2", actor_name="P2", speech="first"),
                _event(20, actor_id="P3", actor_name="P3", speech="second"),
                _event(35, actor_id="P2", actor_name="P2", speech="third"),
            )
        )
    )
    checkpoint = third.information_state.private_memory[0]["context_checkpoint"]
    assert checkpoint["visible_seq"] == 35
    assert checkpoint["delta_event_count"] == 0
    assert (
        checkpoint["memory_version"]
        == second.information_state.private_memory[0]["context_checkpoint"]["memory_version"]
    )


def test_public_phase_summary_merges_only_public_events() -> None:
    service = ActorMemoryService()
    prepared = service.prepare(
        _request(
            events=(
                _event(1, event_type="CHAT_MESSAGE", actor_id="P2", actor_name="P2", speech="质疑 P3"),
                _event(2, event_type="VOTE_CAST", voter_id="P2", target_id="P3"),
                _event(3, event_type="PRIVATE_INFO", visibility="private", message="secret result"),
                _event(4, event_type="PLAYER_DIED", player_id="P4", reason="vote"),
            )
        )
    )
    memory = prepared.information_state.private_memory[0]
    summaries = memory["public_phase_summaries"]
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["event_count"] == 3
    assert len(summary["speeches"]) == 1
    assert len(summary["votes"]) == 1
    assert len(summary["deaths"]) == 1
    assert "secret result" not in str(summary)


def test_public_phase_summary_is_incremental() -> None:
    service = ActorMemoryService()
    first = service.prepare(_request(events=(_event(1, actor_id="P2", actor_name="P2", speech="first"),)))
    first_summary = dict(first.information_state.private_memory[0]["public_phase_summaries"][0])
    second = service.prepare(
        _request(
            events=(
                _event(1, actor_id="P2", actor_name="P2", speech="first"),
                _event(2, actor_id="P3", actor_name="P3", speech="second"),
            )
        )
    )
    second_summary = second.information_state.private_memory[0]["public_phase_summaries"][0]
    assert first_summary["event_count"] == 1
    assert second_summary["event_count"] == 2
    assert second_summary["last_seq"] == 2


def _vote(seq, target="P3", *, day=1, phase="DAY_VOTE", **flags):
    return dict(_event(seq, event_type="VOTE_CAST", voter_id="P2", target_id=target, **flags), day=day, phase=phase)


def _memory(*events):
    service = ActorMemoryService()
    req = _request(events=events)
    service.prepare(req)
    return service.get_state(req.episode_id, req.actor.actor_id)


def test_kept_public_vote_commitment_builds_trust_without_certifying_identity():
    pledge = _event(1, actor_id="P2", speech="今天我投丙。")
    ballot = _vote(2)
    service = ActorMemoryService()
    request = _request(events=(pledge, ballot))
    service.prepare(request)
    state = service.get_state(request.episode_id, request.actor.actor_id)
    trust = state.relationships["P2"].trust
    assert trust > 0
    assert state.beliefs["P2"].wolf_probability == 0.5
    service.prepare(request)
    assert state.relationships["P2"].trust == trust
    restored = ActorMemoryState.from_dict(_memory(pledge).to_dict())
    CognitiveMemoryReducer().update(restored, request)
    assert restored.relationships == state.relationships
    assert restored.beliefs == state.beliefs


@pytest.mark.parametrize(
    "events",
    [
        (_vote(2, "P1", is_pk_vote=True),),
        (_vote(2, "P1", day=2),),
        (_vote(2, "P1", phase="DAY_BADGE_ELECTION", badge_election=True),),
        (_event(2, actor_id="P2", speech="我收回对丙的表态。"), _vote(3, "P1")),
        (_event(2, actor_id="P2", speech="我不再投丙了。"), _vote(3, "P1")),
        (dict(_vote(2, "P1"), visibility="private"),),
    ],
)
def test_no_broken_vote_outside_active_public_commitment(events):
    state = _memory(_event(1, actor_id="P2", speech="我投丙。"), *events)
    assert not any(c.kind == "contradiction" for c in state.claims)
    assert state.beliefs["P2"].wolf_probability == 0.5


def test_badge_vote_for_me_is_not_a_threat():
    state = _memory(_vote(1, "P1", phase="DAY_BADGE_ELECTION", badge_election=True))
    assert state.relationships["P2"].trust >= 0
    assert state.relationships["P2"].threat == 0
    assert state.affect.social_pressure == 0
    assert state.episodic[-1].valence >= 0


@pytest.mark.parametrize(
    "speech",
    [
        "我不投丙。",
        "我昨天投了丙。",
        "我听说甲要投丙。",
        "我投丙吗？",
        "如果我投丙呢？",
        "我不会投丙。",
        "我收回投丙的决定。",
    ],
)
def test_non_commitments_do_not_create_an_obligation(speech):
    state = _memory(_event(1, actor_id="P2", speech=speech))
    assert not any(c.kind == "vote_commitment" for c in state.claims)


def test_seat_ten_is_not_seat_one_and_day_numbers_are_not_seats():
    request = _request(actor_id="2", events=(_event(1, actor_id="2", speech="第3天。我投10号。"),))
    request.information_state.observation["players"] = [
        {"id": str(n), "seat": n, "name": f"玩家{n}"} for n in range(1, 13)
    ]
    result = ActorMemoryService().prepare(request)
    claims = result.information_state.private_memory[0]["recent_claims"]
    assert [c["target_id"] for c in claims if c["kind"] == "vote_commitment"] == ["10"]


@pytest.mark.parametrize("line", ["我验了丙。", "我打算查验丙。", "丙是查杀吗？", "听说丙是金水。", "甲说丙是查杀。"])
def test_unresolved_or_reported_check_is_not_the_speakers_divination(line):
    state = _memory(_event(1, actor_id="P2", speech=line))
    assert not any(c.kind == "check_claim" for c in state.claims)
    assert state.beliefs["P3"].wolf_probability == 0.5


def test_repetition_by_one_source_is_not_independent_evidence():
    claim = _event(1, actor_id="P2", speech="我怀疑丙。")
    repeat = _event(2, actor_id="P2", speech="我仍然怀疑丙。")
    assert _memory(claim).beliefs["P3"] == _memory(claim, repeat).beliefs["P3"]
    assert (
        _memory(claim, repeat, _event(3, actor_id="P1", speech="我怀疑丙。")).beliefs["P3"]
        == _memory(claim).beliefs["P3"]
    )


@pytest.mark.parametrize("wolf", [True, False])
def test_public_claim_cannot_overwrite_private_result_or_change_another_actors_view(wolf):
    check = _event(1, event_type="PRIVATE_INFO", visibility="private", kind="seer_result", target_id="P3", is_wolf=wolf)
    speech = _event(2, actor_id="P2", speech="丙是金水。" if wolf else "丙是查杀。")
    expected = _memory(check).beliefs["P3"]
    state = _memory(check, speech)
    assert state.beliefs["P3"] == expected
    assert any(c.kind == "check_claim" for c in state.claims)
    assert _memory(speech).beliefs["P3"].confidence < 1
    restored = ActorMemoryState.from_dict(_memory(check).to_dict())
    CognitiveMemoryReducer().update(restored, _request(events=(speech,)))
    assert restored.beliefs["P3"] == expected


def test_teammate_is_known_despite_public_doubt():
    request = _request(events=(_event(1, actor_id="P3", speech="乙是金水。"),))
    request.information_state.observation["known_wolves"] = [{"id": "P2"}]
    service = ActorMemoryService()
    service.prepare(request)
    assert service.get_state(request.episode_id, "P1").beliefs["P2"].wolf_probability == 1


def test_private_check_is_restored_from_verified_full_history_when_loading_old_memory():
    check = _event(
        1, event_type="PRIVATE_INFO", visibility="private", kind="seer_result", target_id="P3", is_wolf=False
    )
    old = _memory(check).to_dict()
    old["beliefs"]["P3"].pop("private_result", None)
    old["beliefs"]["P3"]["wolf_probability"] = 0.41
    state = ActorMemoryState.from_dict(old)
    reducer = CognitiveMemoryReducer()
    speech = _event(2, actor_id="P2", speech="丙是查杀。")
    request = _request(events=(check, speech))
    reducer.update(state, request)
    assert state.beliefs["P3"] == _memory(check).beliefs["P3"]
    assert state.last_delta_event_count == 1
    assert len(state.episodic) == 2


def test_explicit_retraction_without_new_target_cancels_pending_pledge():
    state = _memory(
        _event(1, actor_id="P2", speech="我投丙。"), _event(2, actor_id="P2", speech="我收回刚才的票。"), _vote(3, "P1")
    )
    assert not any(c.kind == "contradiction" for c in state.claims)
    assert next(c for c in state.claims if c.kind == "vote_commitment").retracted


def test_new_vote_day_overrides_old_pledge_but_does_not_count_old_one_again():
    prev = _event(1, actor_id="P2", speech="我投丙。")
    now = dict(_event(3, actor_id="P2", speech="我投丙。"), day=2)
    state = _memory(prev, _vote(2), now, _vote(4, "P1", day=2))
    assert sum(c.kind == "contradiction" for c in state.claims) == 1
    assert state.relationships["P2"].trust < 0


def test_multiple_seat_commitments_in_one_sentence_do_not_count_as_settled():
    request = _request(events=(_event(1, actor_id="P2", speech="我投3号。我投1号。"),))
    for seat, player in enumerate(request.information_state.observation["players"], 1):
        player["seat"] = seat
    result = ActorMemoryService().prepare(request)
    assert not any(c["kind"] == "vote_commitment" for c in result.information_state.private_memory[0]["recent_claims"])


def test_memory_decay_depends_on_event_day_instead_of_request_batch():
    first = (_event(1, actor_id="P2", speech="我投丙。"), _vote(2, "P1"))
    second = dict(_event(3, actor_id="P2", speech="今天先听听。"), day=2)
    request = _request(events=(*first, second))
    request.information_state.observation["day"] = 2
    fresh = ActorMemoryState(request.episode_id, "P1")
    restored = ActorMemoryState.from_dict(_memory(*first).to_dict())
    reducer = CognitiveMemoryReducer()
    reducer.update(fresh, request)
    reducer.update(restored, request)
    assert fresh.relationships == restored.relationships
    assert fresh.affect == restored.affect
    assert fresh.beliefs == restored.beliefs


def test_duplicate_vote_event_in_same_delivery_only_changes_trust_once():
    pledge = _event(1, actor_id="P2", speech="我投丙。")
    ballot = _vote(2)
    assert _memory(pledge, ballot, ballot).relationships == _memory(pledge, ballot).relationships


def test_private_or_hypothetical_role_claim_does_not_create_a_public_identity():
    state = _memory(
        _event(1, actor_id="P2", speech="如果我是预言家，我应该先验谁？"),
        _event(2, actor_id="P2", visibility="private", speech="我是女巫。"),
    )
    assert not state.claims


def test_withdrawing_vote_does_not_erase_a_separate_check():
    state = _memory(
        _event(1, actor_id="P2", speech="丙是查杀。"),
        _event(2, actor_id="P2", speech="我投丙。"),
        _event(3, actor_id="P2", speech="我收回刚才的票。"),
        _vote(4, "P1"),
    )
    assert not next(c for c in state.claims if c.kind == "check_claim").retracted
    assert next(c for c in state.claims if c.kind == "vote_commitment").retracted
    assert not any(c.kind == "contradiction" for c in state.claims)


def test_only_observer_who_can_refute_a_false_check_distrusts_the_speaker():
    speech = _event(2, actor_id="P2", speech="丙是查杀。")
    check = _event(
        1, event_type="PRIVATE_INFO", visibility="private", kind="seer_result", target_id="P3", is_wolf=False
    )
    observer = _memory(speech)
    seer = _memory(check, speech)
    assert observer.relationships["P2"].trust == 0
    assert seer.relationships["P2"].trust < 0
    assert seer.claims == observer.claims
    assert seer.evidence_graph == observer.evidence_graph
    assert not any(c.kind == "contradiction" for c in seer.claims)
    assert (
        _memory(check, speech, _event(3, actor_id="P2", speech="丙是查杀。")).relationships["P2"]
        == seer.relationships["P2"]
    )


def test_accused_villager_can_use_own_role_without_inventing_a_private_check():
    service = ActorMemoryService()
    req = _request(events=(_event(1, actor_id="P2", speech="甲是查杀。"),))
    req.domain_metadata["alignment"] = "village"
    result = service.prepare(req)
    state = service.get_state(req.episode_id, "P1")
    assert state.relationships["P2"].trust < 0
    assert "P1" not in state.beliefs
    assert not result.information_state.private_memory[0]["confirmed_private_facts"]


def test_teammate_relationship_does_not_reset_when_no_events_arrive():
    service = ActorMemoryService()
    req = _request(events=(_vote(1, "P1"),))
    req.information_state.observation["known_wolves"] = [{"id": "P2"}]
    service.prepare(req)
    state = service.get_state(req.episode_id, "P1")
    prior = state.relationships["P2"].trust
    service.prepare(req)
    assert state.relationships["P2"].trust == prior
