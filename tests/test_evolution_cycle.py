from dataclasses import asdict

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.models import AgentDecision
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import Player
from backend.db.models import PublishedReview
from backend.db.models import StrategyPatch
from backend.db.models import TrackCPostGameJob
from backend.eval.evolution import PatchOperation
from backend.eval.evolution import TournamentRunner
from backend.infrastructure.persistence import evolution
from backend.infrastructure.persistence import strategy
from backend.interfaces.http import research
from tests.test_track_c_evolution import _metrics


@pytest.fixture
def sessions(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    for module in (strategy, evolution):
        monkeypatch.setattr(module, "init_db", lambda: None)
        monkeypatch.setattr(module, "SessionLocal", factory)
    yield factory
    engine.dispose()


@pytest.mark.parametrize("expected", ["promoted", "needs_more_trials", "rolled_back"])
def test_cycle_persists_paired_result_and_passes_patch_only_to_candidate(sessions, monkeypatch, expected):
    change = PatchOperation("add", "speech_policy", "投票前先解释公开票型", "测试")
    row = {
        "patch_type": "role_strategy",
        "target_role": "Seer",
        "from_version": "base",
        "to_version": "candidate",
        "operations": [asdict(change)],
    }
    with sessions.begin() as db:
        db.add(StrategyPatch(id="patch", **row))
    monkeypatch.setattr(
        evolution, "run_dream_job", lambda *a, **kw: {"candidate_patches": [{"patch_id": "patch", **row}]}
    )
    monkeypatch.setattr(evolution, "_build_bc_acceptance_audit_from_db", lambda *a, **kw: {})
    seen = []

    def simulate(self, seed, version, role, *, strategy_patch_ops=None):
        seen.append((version, strategy_patch_ops))
        gain = version == "candidate" and expected != "needs_more_trials"
        metric = _metrics(version, 85 if gain else 50, 0.8 if gain else 0.4)
        metric.metadata.update(tournament_seed=seed, target_role=role)
        if gain and expected == "rolled_back":
            metric.metadata.update(fallback_count=1)
        return metric

    monkeypatch.setattr(TournamentRunner, "_run_seed", simulate)
    result = evolution.run_evolution_cycle()
    assert seen == [("base", None)] * 20 + [("candidate", [change])] * 20
    assert result["summary"][expected] == 1
    assert result["patch_results"][0]["tournament"]["decision"]["status"] == expected
    dashboard = evolution.get_evolution_dashboard()
    assert dashboard["patches"][0]["status"] == expected
    assert dashboard["tournaments"][0]["status"] == expected
    assert dashboard["tournaments"][0]["comparison"]["paired"]["num_seeds"] == 20


def test_bad_seeds_do_not_start_dream_or_model_work(monkeypatch):
    monkeypatch.setattr(evolution, "run_dream_job", lambda *a, **kw: pytest.fail("unexpected side effect"))
    for seeds in ([], [1] * 20, [*range(19), True], "oops"):
        with pytest.raises(HTTPException) as error:
            research.run_evolution_cycle({"seeds": seeds})
        assert error.value.status_code == 422


def test_manual_learning_reuses_recall_eligibility(sessions, monkeypatch):
    with sessions.begin() as db:
        for mid in ("missing", "blocked", "fake", "empty", "ok"):
            db.add(Game(id=mid, status="finished"))
            db.add(PublishedReview(game_id=mid, status="approved", publish_allowed=True, report_json={"game_id": mid}))
            if mid != "missing":
                db.add(
                    TrackCPostGameJob(
                        game_id=mid,
                        status="completed",
                        extra_metadata={"learning_status": "blocked" if mid == "blocked" else "completed"},
                    )
                )
            if mid != "empty":
                player = Player(game_id=mid, name="示例", seat_no=1, role="Seer")
                db.add(player)
                db.flush()
                db.add(AgentDecision(game_id=mid, player_id=player.id, provider="fake" if mid == "fake" else "local"))

    seen = []

    def observe(payload):
        seen.append(payload["game_id"])
        from types import SimpleNamespace

        return SimpleNamespace(metadata={})

    monkeypatch.setattr(strategy, "reconstruct_review_report", observe)
    from backend.eval.evolution import DreamJob

    def capture(self, reports):
        assert seen == ["ok"]
        raise StopIteration

    monkeypatch.setattr(DreamJob, "run", capture)
    with pytest.raises(StopIteration):
        strategy.run_dream_job()
    monkeypatch.setattr(
        strategy, "get_review_reports", lambda mid: {"status": "approved", "review_report": {"game_id": mid}}
    )
    for mid in ("missing", "blocked", "fake", "empty"):
        assert strategy.extract_strategy_knowledge_from_game(mid) == []
    assert seen == ["ok"]
