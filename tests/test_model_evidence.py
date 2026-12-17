"""Only charge a player for decisions attributable to a real model."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.models import AgentDecision
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import Player
from backend.eval.report_html import HTMLReviewRenderer
from backend.infrastructure.persistence import leaderboards as boards


@pytest.fixture
def ledger(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(boards, "init_db", lambda: None)
    monkeypatch.setattr(boards, "SessionLocal", sessions)

    def add(mid, versions=("a",), provider="local", early=False, **metadata):
        with sessions.begin() as db:
            db.add(Game(id=mid, status="finished", winner="village"))
            for seat, version in enumerate(versions, 1):
                pid = f"{mid}-{seat}"
                dead = early and seat == 1
                db.add(
                    Player(
                        id=pid,
                        game_id=mid,
                        seat_no=seat,
                        name=pid,
                        role="Villager",
                        agent_type="harness",
                        model_name="lab/qwen",
                        is_alive=not dead,
                        death_day=1 if dead else None,
                    )
                )
                if not dead:
                    db.add(
                        AgentDecision(
                            game_id=mid,
                            player_id=pid,
                            provider=provider,
                            model_name="lab/qwen",
                            decision_metadata={"strategy_version": version, "model_backed": True, **metadata},
                        )
                    )

    yield add
    engine.dispose()


def test_default_matrix_matches_attribution_and_separates_version_from_model(ledger):
    ledger("g1", ("a", "b", "a"))
    ledger("g2", ("a",), policy_overridden=True)
    ledger("early", ("a", "a"), early=True)
    ledger("synthetic", provider="fake")
    ledger("unknown", provider="")
    ledger("fallback", fallback=True)
    ledger("bot", model_backed=False)
    ledger("inactive", early=True)
    result = boards.get_role_model_leaderboard()
    assert result["sample"]["games"] == boards.get_strategy_attribution()["sample"]["games"] == 3
    assert result["sample"]["unobserved_seats"] == 1
    assert boards.get_role_model_leaderboard(llm_only=False)["sample"]["games"] == 8
    assert boards.get_strategy_attribution(game_ids=[])["sample"]["games"] == 0
    assert boards.get_role_model_leaderboard(game_ids=[])["agents"] == []
    versions = {agent["strategy_version"]: agent for agent in result["agents"]}
    a = versions["a"]
    assert a["model_name"] == "lab/qwen"
    assert a["distinct_games"] == a["by_role"]["Villager"]["distinct_games"] == 3
    assert a["seats"] == a["games"] == a["wins"] == 4
    assert a["interventions"] == 1 and a["intervention_rate"] == 0.25
    assert versions["b"]["distinct_games"] == 1
    assert versions["unknown"]["decisions"] == 0


def test_provenance_is_not_the_agent_class():
    from backend.eval.provenance import model_player_ids

    players = [
        SimpleNamespace(id=i, is_ai=i != "human", agent_type="llm" if i == "legacy" else "harness")
        for i in ("real", "fake", "absent", "fallback", "human", "legacy")
    ]
    rows = [
        SimpleNamespace(
            player_id=p.id,
            provider="fake" if p.id == "fake" else "local",
            metadata={"model_backed": True, "fallback_used": p.id == "fallback"},
        )
        for p in players
        if p.id not in ("legacy", "absent")
    ]
    assert model_player_ids(players, rows) == {"real"}
    assert model_player_ids(players, []) == {"legacy"}


def test_report_shows_actual_options_and_limits_of_replay():
    html = HTMLReviewRenderer()._build_counterfactuals(
        [
            {
                "original_decision": "投给<2号>",
                "alternative_decision": "投给3号",
                "effect_type": "exact_recalculation",
                "assumptions": ["private"],
                "confidence": 0.98,
                "expected_effect": "触发加赛",
            }
        ]
    )
    assert "投给&lt;2号&gt;" in html and "投给3号" in html and "规则重算" in html
    assert "private" not in html and "98%" not in html


def test_counterfactual_credits_the_actual_voter_not_every_other_ballot():
    from backend.eval.review import CounterfactualAnalyzer
    from tests.test_track_b_vote_replay import _sample

    state = _sample()
    analyzer = CounterfactualAnalyzer()
    (case,) = analyzer._vote_cases(state, [], [])
    by_id = {e.id: e for e in state.events}
    by_id[case.evidence_event_ids[-1]].payload["agent_fallback"] = True
    assert analyzer._is_llm_decision(case, state, {case.actor_id})
    by_id[case.evidence_event_ids[0]].payload["agent_fallback"] = True
    assert not analyzer._is_llm_decision(case, state, {case.actor_id})


def test_replay_failure_and_no_eligible_actor_are_distinguishable(monkeypatch):
    from backend.eval.review import CounterfactualAnalyzer
    from tests.test_track_b_vote_replay import _sample

    state = _sample()
    analyzer = CounterfactualAnalyzer()

    def broken(*args):
        raise ValueError("private payload")

    broken.__name__ = "_vote_cases"
    monkeypatch.setattr(analyzer, "_vote_cases", broken)
    metrics = SimpleNamespace(metadata={})
    analyzer.analyze(state, metrics, bad_cases=[], turning_points=[], review_bonuses=[])
    audit = metrics.metadata["counterfactual_audit"]
    assert audit["failed_methods"] == ["vote"] and "private payload" not in str(audit)
    for p in state.players:
        p.agent_type = "harness"
    analyzer.analyze(state, metrics, bad_cases=[], turning_points=[], review_bonuses=[])
    assert metrics.metadata["counterfactual_audit"]["status"] == "missing_source"


def test_unfiltered_rows_keep_distinct_evidence_types(ledger):
    ledger("fake", provider="fake")
    ledger("model")
    ledger("missing", provider="")
    ledger("degraded", fallback_used=True)
    groups = boards.get_role_model_leaderboard(llm_only=False)
    assert {a["source"] for a in groups["agents"]} == {"model", "simulation", "unknown", "fallback"}
    assert len(groups["matrix"]) == 4
    assert [a["source"] for a in boards.get_role_model_leaderboard()["agents"]] == ["model"]


def test_missing_vote_evidence_does_not_look_like_no_opportunity():
    from backend.eval.review import CounterfactualAnalyzer
    from tests.test_track_b_vote_replay import _sample

    state = _sample()
    state.events = [state.events[0], state.events[-1]]
    metrics = SimpleNamespace(metadata={})
    cases = CounterfactualAnalyzer().analyze(state, metrics, bad_cases=[], turning_points=[], review_bonuses=[])
    audit = metrics.metadata["counterfactual_audit"]
    assert audit["incomplete_vote_days"] == [3]
    assert audit["status"] == "incomplete"
    assert not cases
    assert "票据不完整或无法重现" in HTMLReviewRenderer()._build_counterfactuals([], audit)
