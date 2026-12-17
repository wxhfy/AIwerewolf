"""Separate operational evidence from the all-model win-rate sample."""

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from backend.db.models import AgentDecision
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import Player
from backend.infrastructure.persistence import leaderboards as boards


@pytest.fixture
def ledger(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(boards, "init_db", lambda: None)
    monkeypatch.setattr(boards, "SessionLocal", sessions)

    def add(mid, roles, actions, *, winner="wolf", pack="standard"):
        with sessions.begin() as db:
            db.add(Game(id=mid, rule_pack_id=pack, status="finished", winner=winner))
            for i, role in enumerate(roles):
                db.add(
                    Player(
                        id=f"{mid}-{i}",
                        name="private-name",
                        game_id=mid,
                        role=role,
                        seat_no=i + 1,
                        agent_type="harness",
                        is_ai=role != "human",
                        model_name="unused",
                    )
                )
            for i, opts in actions:
                values = {
                    "game_id": mid,
                    "player_id": f"{mid}-{i}",
                    "provider": "local",
                    "model_name": "lab/qwen",
                    "raw_output": "private-output",
                    "prompt_version": "p1",
                    "decision_metadata": {"strategy_version": "alpha"},
                }
                db.add(AgentDecision(**{**values, **opts}))

    yield add, engine
    engine.dispose()


def test_diagnostic_sample_keeps_fallback_without_inflating_side_wins(ledger):
    add, engine = ledger
    actions = [
        (
            0,
            {
                "request_id": "private-request",
                "latency_ms": 0,
                "prompt_tokens": 30,
                "completion_tokens": 0,
                "decision_metadata": {"strategy_version": "alpha", "fallback": False, "repair_used": False},
            },
        ),
        (
            0,
            {
                "request_id": "private-request",
                "latency_ms": 0,
                "prompt_tokens": 30,
                "completion_tokens": 0,
                "decision_metadata": {
                    "strategy_version": "alpha",
                    "fallback_used": True,
                    "speech_vote_repaired": True,
                    "repair_used": True,
                },
                "is_valid": False,
            },
        ),
        (1, {"prompt_tokens": 10, "completion_tokens": 20, "latency_ms": 200}),
        (2, {"prompt_tokens": 10}),  # partial usage is unknown
        (3, {"provider": "fake"}),
        (4, {}),
    ]
    add("private-game", ["Werewolf", "Werewolf", "Villager", "Seer", "human"], actions)
    add("other-game", ["Werewolf", "Villager", "Seer", "Guard", "Hunter"], [(0, {}), (1, {})], winner="village")
    queries = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, sql, *args: queries.append(sql))
    response = boards.get_role_model_leaderboard()
    assert len(queries) == 3
    assert not any("raw_output" in q or "parsed_action" in q or "observation" in q for q in queries)
    assert response["sample"]["games"] == 0 and response["agents"] == []
    (row,) = response["diagnostics"]
    assert row == boards.get_role_model_leaderboard(llm_only=False)["diagnostics"][0]
    assert row["distinct_games"] == 2 and row["seats"] == 5 and row["player_count"] == 5
    assert row["decisions"] == 6 and row["requests"] == 5
    assert row["wolf"] == row["village"] == {"games": 2, "wins": 1, "win_rate": 0.5}
    assert row["invalid"] == {"observed": 6, "count": 1, "rate": 0.1667}
    assert row["fallback"] == row["repair"] == {"observed": 2, "count": 1, "rate": 0.5}
    assert row["tokens"] == {"observed": 2, "coverage": 0.4, "total": 60, "p50": 30, "p95": 30}
    assert row["latency_ms"] == {"observed": 2, "coverage": 0.4, "p50": 0, "p95": 200}
    assert all(t not in json.dumps(row) for t in ("private", "Werewolf", "Seer", "Villager", "unused"))
    assert boards.get_role_model_leaderboard(game_ids=[])["diagnostics"] == []
    assert boards.get_role_model_leaderboard(game_ids=["other-game"])["diagnostics"][0]["seats"] == 2


def test_group_keys_missing_data_and_changes_within_one_seat(ledger):
    add, engine = ledger
    for i, opts in enumerate(
        [
            {},
            {"provider": "cloud"},
            {"model_name": "other"},
            {"prompt_version": "p2"},
            {"decision_metadata": {"strategy_version": "beta"}},
        ]
    ):
        add(str(i), ["Werewolf"], [(0, opts)])
    add("pack", ["Werewolf"], [(0, {})], pack="other")
    add("count", ["Werewolf", "Villager"], [(0, {})])
    add("mixed", ["Villager"], [(0, {}), (0, {"model_name": "other"})], winner=None)
    with engine.begin() as conn:
        conn.execute(update(AgentDecision).values(is_valid=None))
    rows = boards.get_role_model_leaderboard()["diagnostics"]
    assert len(rows) == 8
    mixed = next(r for r in rows if r["model_name"] == "mixed")
    assert mixed["village"] == mixed["wolf"] == {"games": 0, "wins": 0, "win_rate": None}
    assert mixed["invalid"] == mixed["fallback"] == mixed["repair"] == {"observed": 0, "count": None, "rate": None}
    assert mixed["tokens"] == {"observed": 0, "coverage": 0, "total": None, "p50": None, "p95": None}
    assert mixed["latency_ms"] == {"observed": 0, "coverage": 0, "p50": None, "p95": None}


def test_real_fallback_not_mixed_with_simulation_or_rule_decisions(ledger):
    add, _ = ledger
    for i, opts in enumerate(
        [
            {"provider": "mock"},
            {"provider": ""},
            {"decision_metadata": {"model_backed": False}},
            {"decision_metadata": {"source": "human"}},
            {"provider": "fake", "decision_metadata": {"fallback": True}},
            {"decision_metadata": {"safe_degradation_used": True}},
        ]
    ):
        add(str(i), ["Villager"], [(0, opts)])
    (row,) = boards.get_role_model_leaderboard()["diagnostics"]
    assert row["decisions"] == row["seats"] == 1
    assert row["fallback"]["rate"] == 1 and row["wolf"]["win_rate"] is None


def test_role_matrix_handler_nearest_rank_and_explicit_missing_requests(ledger):
    from backend.interfaces.http.statistics import leaderboard_role_matrix

    add, _ = ledger
    actions = [(0, {"prompt_tokens": i, "completion_tokens": 0, "latency_ms": i}) for i in range(1, 21)]
    actions.append((0, {"latency_ms": -1, "prompt_tokens": -1, "completion_tokens": 2}))
    add("percentiles", ["Villager"], actions)
    (row,) = leaderboard_role_matrix()["diagnostics"]
    assert row["requests"] == 21
    for metric in (row["latency_ms"], row["tokens"]):
        assert metric["observed"] == 20 and metric["coverage"] == 0.9524
        assert metric["p50"] == 10 and metric["p95"] == 19
    assert row["tokens"]["total"] == 210
    assert leaderboard_role_matrix(since_iso="2099-12-31")["diagnostics"] == []


@pytest.mark.parametrize("reverse", [True, False])
def test_conflicting_request_measurements_are_unknown_per_metric(ledger, reverse):
    add, _ = ledger
    actions = [
        (0, {"request_id": req, "prompt_tokens": tokens, "completion_tokens": 0, "latency_ms": duration})
        for req, tokens, duration in (
            ("a", 10, 0),
            ("a", 20, 0),
            ("a", 10, None),
            ("b", 30, 1),
            ("b", None, 2),
            ("b", 30, 2),
        )
    ]
    add("same-seat", ["Witch"], actions[::-1] if reverse else actions)
    (row,) = boards.get_role_model_leaderboard()["diagnostics"]
    assert row["requests"] == 2
    assert row["tokens"] == {"observed": 1, "coverage": 0.5, "total": 30, "p50": 30, "p95": 30}
    assert row["latency_ms"] == {"observed": 1, "coverage": 0.5, "p50": 0, "p95": 0}
