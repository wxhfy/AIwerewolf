"""A bounded reply belongs to the public day and must survive a worker restart."""

import json

import pytest

from backend.application.matches.spec import MatchExecutionSpec
from backend.engine.game import WerewolfGame
from backend.engine.models import ActionType
from backend.engine.models import Decision
from backend.engine.models import EventType
from backend.engine.models import Phase


def _table():
    game = WerewolfGame(seed=7, player_count=7)
    game.initialize()
    game.state.day = 1
    return game


def test_new_job_freezes_reply_rule_legacy_job_preserves_the_old_request_order():
    spec = MatchExecutionSpec.from_game(
        _table(), room_id="test", seed=7, agent_type="llm", rule_pack_id="wolfcha-default"
    )
    payload = spec.to_dict()
    assert payload.pop("day_reply_enabled") is True
    assert MatchExecutionSpec.from_dict(spec.to_dict()).day_reply_enabled
    assert not MatchExecutionSpec.from_dict(payload).day_reply_enabled
    assert not MatchExecutionSpec.from_dict({**payload, "day_reply_enabled": "false"}).day_reply_enabled


@pytest.mark.parametrize(
    "lines,reply_seat",
    [
        ({3: "1号，你为什么不相信2号？", 6: "4号，你为什么改口？"}, 4),
        ({3: "1号，你为什么不相信2号？", 6: "4号，你为什么改口？", 7: "4号的发言不太好。"}, 4),
        ({1: "4号，你为什么改口？"}, None),
        ({4: "1号，你为什么怀疑2号？"}, 1),
        ({5: "4号的发言有问题，大家怎么看？"}, None),
        ({6: "1号，你支持2号吗？3号，你呢？"}, None),
        ({6: "4号，你为什么改口？", 7: "我收回刚才的问题。"}, 4),
    ],
)
def test_one_public_reply_after_regular_turns_and_no_chain(lines, reply_seat):
    game = _table()
    game.day_reply_enabled = True
    order = []

    def scripted(player, request):
        assert request == "TALK"
        order.append(player.seat)
        speech = lines.get(player.seat, "我先听听其他人。") if len(order) <= 7 else "2号，你为什么支持3号？"
        return Decision(player.id, ActionType.TALK, speech=speech)

    game._sequential_public_speech = scripted
    game._speech_phase()
    game._speech_phase()
    assert order == list(range(1, 8)) + ([reply_seat] if reply_seat else [])
    chats = [e for e in game.state.events if e.type == EventType.CHAT_MESSAGE and e.phase == Phase.DAY_SPEECH]
    if reply_seat:
        ref = chats[-1].payload["reply_to_seq"]
        assert len([e for e in chats if e.payload.get("reply_to_seq")]) == 1
        assert any(e.seq == ref and f"{reply_seat}号" in e.payload["speech"] for e in chats[:-1])


@pytest.mark.parametrize("enabled,holder", [(False, None), (True, 1)])
def test_legacy_or_sheriff_with_closing_has_no_duplicate_reply(enabled, holder):
    game = _table()
    game.day_reply_enabled = enabled
    if holder:
        game.state.badge.holder_id = next(p.id for p in game.state.players if p.seat == holder)
        game._day_speech_order = lambda: sorted(game.state.alive_players, key=lambda p: p.seat)
    game._sequential_public_speech = lambda p, _: Decision(
        p.id, ActionType.TALK, speech="1号，你凭什么怀疑4号？" if p.seat == 7 else "我先听听。"
    )
    game._speech_phase()
    assert len([e for e in game.state.events if e.type == EventType.CHAT_MESSAGE]) == 7


def test_reply_is_verified_scored_and_recovered_exactly_once(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.application.matches import executor
    from backend.application.matches.repository import MatchJobRepository
    from backend.application.matches.timeline import model_table
    from backend.db.database import SessionLocal
    from backend.db.models import MatchJob
    from backend.db.persist import get_match_checkpoint
    from backend.eval.dialogue_quality import score_public_dialogue
    from backend.eval.post_game import build_scoring_inputs
    from backend.llm.fake import FakeLLMClient

    original = FakeLLMClient._harness_response
    replies = []
    speakers = []

    def speech(self, text):
        result = original(self, text)
        payload = json.loads(text.split("AIWEREWOLF_HARNESS_DECISION", 1)[1])
        context = payload["decision_context"]
        if context["situation"]["phase"] != "DAY_SPEECH" or context["situation"]["day"] != 1:
            return result
        if payload.get("reply_to"):
            replies.append(payload["reply_to"]["seq"])
            line = "因为没人交代改变判断的理由，所以我坚持先听解释再考虑改票。"
        else:
            seat = context["identity"]["seat"]
            line = f"{speakers[0]}号，你为什么坚持先听解释再考虑改票？" if speakers else "我打算先听解释再考虑改票。"
            speakers.append(seat)
        result["choices"][0]["message"]["content"] = json.dumps({"option_id": "talk", "response": {"speech": line}})
        return result

    monkeypatch.setattr(FakeLLMClient, "_harness_response", speech)
    with TestClient(app) as client:
        room = client.post("/api/rooms?seed=7&player_count=9&agent_type=llm").json()["id"]
        mid = client.post(f"/api/rooms/{room}/start").json()["match_id"]
    jobs = MatchJobRepository()
    first = jobs.claim_game(mid, "before")
    persist = executor.persist_snapshot

    def interrupt(state, **kwargs):
        persist(state, **kwargs)
        if state.events and state.events[-1].payload.get("reply_to_seq"):
            raise RuntimeError("after reply")

    with monkeypatch.context() as m:
        m.setattr(executor, "persist_snapshot", interrupt)
        with pytest.raises(RuntimeError, match="after reply"):
            executor.MatchExecutor(jobs, worker_id="before").execute(first)
    cp = get_match_checkpoint(mid)
    jobs.fail(first.id, "before", "interrupted")
    with SessionLocal.begin() as db:
        db.get(MatchJob, first.id).retry_at = None
    retry = jobs.claim_game(mid, "after")
    result = executor.MatchExecutor(jobs, worker_id="after").execute(retry)
    assert len(replies) == 1
    events = [e for e in result.events if e.day == 1 and e.payload.get("reply_to_seq")]
    assert len(events) == 1 and events[0].payload["reply_to_seq"] == replies[0]
    assert events[0].id == cp["truth_state"]["events"][-1]["id"]
    table = model_table(result.snapshot(show_private=False))
    assert sum(e.get("hearing") == "reply" for e in table["events"] if e["day"] == 1) == 1
    inputs = build_scoring_inputs(result.decision_records, result)
    answer = next(d for d in inputs if events[0].id in d.get("evidence_event_ids", []))
    assert not answer.get("view_error")
    metric = score_public_dialogue(answer)
    question = next(e for e in result.events if e.seq == replies[0])
    assert metric["mode"] == "reply" and metric["evidence_event_ids"] == [question.id]
