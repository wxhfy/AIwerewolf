import json
import shutil
from hashlib import sha256

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.db.models import AgentDecision
from backend.db.models import Base
from backend.db.models import Game
from backend.db.models import Player
from backend.db.models import PublishedReview
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import TrackCPostGameJob
from backend.domains.werewolf.lessons import advice_for
from backend.engine.rules import get_role_configuration
from scripts.experiments.learned_snapshot import build_snapshot

TIP = advice_for("DAY_VOTE", "Seer", "vote")


def _history(path, *seeds, blocked=None, metadata=None, **changes):
    engine = create_engine(f"sqlite:///{path}")
    tables = (Game, Player, AgentDecision, PublishedReview, TrackCPostGameJob, StrategyKnowledgeDoc)
    Base.metadata.create_all(engine, tables=[cls.__table__ for cls in tables])
    with Session(engine) as db:
        ids = []
        steps = []
        for seed in seeds:
            mid = f"private-match-{seed}"
            ids.append(mid)
            db.add(Game(id=mid, status="finished", seed=""))
            db.add(PublishedReview(game_id=mid, status="approved", publish_allowed=seed != blocked))
            db.add(TrackCPostGameJob(game_id=mid, status="completed", extra_metadata={"learning_status": "completed"}))
            roles = get_role_configuration(7)
            for seat, role in enumerate(roles[seed % 7 :] + roles[: seed % 7], 1):
                player_id = f"{mid}-seat-{seat}"
                if role.value == "Seer":
                    steps.append(f"step-{player_id}")
                db.add(Player(id=player_id, game_id=mid, seat_no=seat, name="private-name", role=role.value))
                db.add(
                    AgentDecision(
                        id=f"step-{player_id}",
                        phase="DAY_VOTE",
                        game_id=mid,
                        player_id=player_id,
                        provider="local",
                        model_name="test-model",
                        decision_metadata=metadata or {},
                        raw_output="private-speech",
                    )
                )
        attrs = {
            "role": "Seer",
            "phase": "DAY_VOTE",
            "doc_version": "advice-v2",
            "doc_type": "per_step_lesson",
            "recommended_action": TIP,
            "source_report_ids": ids,
            "source_item_ids": steps,
            "quality_score": 0.84,
            "status": "active" if len(ids) > 1 else "candidate",
            "deidentified": True,
            "rationale": "private-rationale",
        }
        db.add(StrategyKnowledgeDoc(**(attrs | changes)))
        db.commit()
    engine.dispose()
    return path


def test_multiple_histories_promote_only_in_memory_and_freeze_anonymous_evidence(tmp_path):
    a = _history(tmp_path / "private-a.sqlite", 1)
    b = _history(tmp_path / "private-b.sqlite", 2)
    before = [sha256(p.read_bytes()).digest() for p in (a, b)]
    assert build_snapshot([a], 7)[0] == {}
    copy = tmp_path / "copy.sqlite"
    shutil.copyfile(a, copy)
    assert build_snapshot([a, copy], 7)[0] == {}
    advice, stats = build_snapshot([a, b], 7)
    assert advice == {"Seer": {"DAY_VOTE": [TIP]}}
    assert stats["source_games"] == stats["source_lineups"] == 2
    assert stats["source_models"] == ["test-model"]
    assert len(stats["source_fingerprint"]) == 64
    assert "private-" not in json.dumps((advice, stats))
    assert TIP not in json.dumps(stats, ensure_ascii=False)
    assert build_snapshot([b, a, a, copy], 7) == (advice, stats)
    assert (
        build_snapshot([a, _history(tmp_path / "c.sqlite", 3)], 7)[1]["source_fingerprint"]
        != stats["source_fingerprint"]
    )
    assert before == [sha256(p.read_bytes()).digest() for p in (a, b)]


def test_active_multi_game_doc_requires_all_sources_and_different_lineups(tmp_path):
    assert build_snapshot([_history(tmp_path / "db.sqlite", 1, 2)], 7)[1]["source_games"] == 2
    assert build_snapshot([_history(tmp_path / "revoked.sqlite", 1, 2, 3, blocked=3)], 7)[0] == {}
    assert build_snapshot([_history(tmp_path / "same.sqlite", 1, 8)], 7)[0] == {}
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(FileNotFoundError):
        build_snapshot([missing], 7)
    assert not missing.exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"blocked": 2},
        {"metadata": {"source": "simulated"}},
        {"metadata": {"fallback_used": True}},
        {"metadata": {"policy_overridden": True}},
        {"source_item_ids": []},
        {"source_item_ids": ["unknown"]},
        {"source_item_ids": ["step-private-match-2-seat-2"]},  # Wrong role.
        {"source_item_ids": ["step-private-match-1-seat-2"]},  # Wrong game.
        {"experiment_id": "lab"},
        {"quality_score": 0.70},
        {"status": "retired"},
        {"human_verdict": "rejected"},
        {"contradiction_count": 1},
        {"deidentified": False},
        {"visibility_scope": "self_private"},
        {"required_public_facts": ["fact"]},
        {"tags": ["audit-only"]},
        {"required_private_state": ["fact"]},
        {"contains_current_game_private_info": True},
        {"min_players": 9},
        {"source_report_ids": ["private-match-1", "private-match-1"]},
        {"recommended_action": "private-speech"},
    ],
)
def test_restricted_lesson_is_not_merged_into_valid_one(tmp_path, changes):
    a = _history(tmp_path / "a.sqlite", 1)
    b = _history(tmp_path / "b.sqlite", 2, **changes)
    advice, stats = build_snapshot([a, b], 7)
    assert not advice and not stats["source_games"] and not stats["source_models"]


def test_rejected_copy_of_a_source_cannot_be_revived_by_an_older_backup(tmp_path):
    live = _history(tmp_path / "approved.sqlite", 1, 2)
    revoked = _history(tmp_path / "revoked.sqlite", 1, 2, blocked=2)
    with pytest.raises(ValueError, match="conflicting histories"):
        build_snapshot([live, revoked], 7)


def test_low_quality_candidates_cannot_be_discarded_to_inflate_average(tmp_path):
    a = _history(tmp_path / "a.sqlite", 1, quality_score=0.76)
    b = _history(tmp_path / "b.sqlite", 2, quality_score=0.76)
    c = _history(tmp_path / "c.sqlite", 3, quality_score=0.70)
    assert build_snapshot([a, b], 7)[0] == {"Seer": {"DAY_VOTE": [TIP]}}
    assert build_snapshot([a, b, c], 7)[0] == {}


def test_evaluation_lineups_must_be_distinct_and_held_out(tmp_path):
    from backend.engine.rules import build_players

    path = _history(tmp_path / "history.sqlite", 1, 2)
    roles = get_role_configuration(7)
    matching = list(roles[1:] + roles[:1])
    seed = next(s for s in range(50000) if [p.role for p in build_players(roles, seed=s)] == matching)
    with pytest.raises(ValueError, match="training"):
        build_snapshot([path], 7, evaluation_seeds=[seed])
    with pytest.raises(ValueError, match="duplicate"):
        build_snapshot([path], 7, evaluation_seeds=[901, 901])
    tips, stats = build_snapshot([path], 7, evaluation_seeds=[901, 902])
    assert tips and stats["held_out_lineups"] == 2
    assert "seat" not in json.dumps(stats)


@pytest.mark.parametrize("change", [{"seat_no": 2}, {"role": "unknown"}, {"role": "Werewolf"}])
def test_malformed_source_cannot_masquerade_as_a_held_out_lineup(tmp_path, change):
    path = _history(tmp_path / "bad.sqlite", 1, 2)
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        player = db.query(Player).filter(Player.game_id == "private-match-1", Player.seat_no == 1).one()
        for key, value in change.items():
            if key == "role" and player.role == value:
                value = "Villager"
            setattr(player, key, value)
        db.commit()
    engine.dispose()
    tips, stats = build_snapshot([path], 7, evaluation_seeds=[901])
    assert tips == {} and stats["source_games"] == 0
