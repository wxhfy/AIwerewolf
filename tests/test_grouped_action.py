"""A single accepted choice can have more than one game effect."""

from uuid import uuid4

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentDecision
from backend.db.models import AgentHarnessEvent
from backend.db.models import Game
from backend.db.models import Player
from backend.infrastructure.persistence.reviews import trace_gaps


def test_only_accepted_witch_pair_can_count_as_one_harness_request():
    init_db()
    mid, actor, request = (uuid4().hex for _ in range(3))
    with SessionLocal.begin() as db:
        db.add(Game(id=mid, status="finished"))
        db.add(Player(id=actor, game_id=mid, seat_no=1, name="W", role="Witch"))
        db.flush()
        for seq, kind in enumerate(("action.accepted", "run.completed")):
            payload = (
                {
                    "action_type": "witch_save_and_poison",
                    "option_id": "witch:save:A:poison:B",
                    "parameters": {"save_target_id": "A", "poison_target_id": "B"},
                }
                if not seq
                else {}
            )
            db.add(
                AgentHarnessEvent(
                    game_id=mid,
                    player_id=actor,
                    request_id=request,
                    seq=seq,
                    event_type=kind,
                    step=1,
                    timestamp_ms=1,
                    payload=payload,
                )
            )
        for action, target in (("witch_save", "A"), ("witch_poison", "B")):
            db.add(
                AgentDecision(
                    game_id=mid,
                    player_id=actor,
                    request_id=request,
                    phase="NIGHT_WITCH_ACTION",
                    day=1,
                    parsed_action={"action_type": action, "target_id": target},
                )
            )
    assert trace_gaps(mid) == 0
    with SessionLocal.begin() as db:
        poison = next(
            d
            for d in db.query(AgentDecision).filter_by(game_id=mid)
            if d.parsed_action["action_type"] == "witch_poison"
        )
        poison.parsed_action = {"action_type": "witch_poison", "target_id": "C"}
    assert trace_gaps(mid) == 1
    with SessionLocal.begin() as db:
        db.delete(
            next(
                d
                for d in db.query(AgentDecision).filter_by(game_id=mid)
                if d.parsed_action["action_type"] == "witch_poison"
            )
        )
    assert trace_gaps(mid) == 1
    with SessionLocal.begin() as db:
        db.query(AgentHarnessEvent).filter_by(game_id=mid, event_type="action.accepted").delete()
    assert trace_gaps(mid) == 0
    with SessionLocal.begin() as db:
        db.add(
            AgentDecision(
                game_id=mid,
                player_id=actor,
                request_id=request,
                phase="NIGHT_WITCH_ACTION",
                day=1,
                parsed_action={"action_type": "witch_save", "target_id": "A"},
            )
        )
    assert trace_gaps(mid) == 1


def test_one_model_choice_with_two_effects_has_one_acknowledgement(monkeypatch):
    import pytest

    from backend.agent_harness.contracts import HarnessResult
    from backend.agent_harness.contracts import ResolvedAction
    from backend.application.matches.executor import build_game
    from backend.engine.models import Phase
    from backend.engine.models import Role

    game = build_game(seed=19, player_count=7)
    game.state.phase = Phase.NIGHT_WITCH_ACTION
    game.state.day = 1
    witch = next(p for p in game.state.players if p.role == Role.WITCH)
    targets = [p.id for p in game.state.players if p != witch]
    game.state.night_actions.wolf_target_id = targets[0]
    action = ResolvedAction(
        option_id=f"witch:save:{targets[0]}:poison:{targets[1]}",
        action_type="witch_save_and_poison",
        parameters={"save_target_id": targets[0], "poison_target_id": targets[1]},
        response={},
    )
    result = HarnessResult(status="completed", action=action, events=(), loaded_skills=(), tool_calls=0)
    monkeypatch.setattr(game.decision_runtime, "run", lambda _: result)
    attempted = []

    def fail(rows):
        attempted.append([r["parsed_action"]["action_type"] for r in rows])
        raise RuntimeError("interrupt commit")

    game.on_decision_persist = fail
    with pytest.raises(RuntimeError, match="interrupt commit"):
        game._ask(witch, "WITCH", many=True)
    assert attempted == [["witch_save", "witch_poison"]]
    assert game.state.decision_records == []
