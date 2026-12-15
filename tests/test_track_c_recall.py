from uuid import uuid4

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


def test_recall_requires_two_approved_sources_and_freezes_only_general_tips():
    from backend.application.matches.recall import snapshot_advice

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        sources = [str(uuid4()), str(uuid4())]
        db.add_all(Game(id=mid, status="finished") for mid in sources)
        reviews = [PublishedReview(game_id=mid, status="approved", publish_allowed=True) for mid in sources]
        db.add_all(reviews)
        advice = advice_for("DAY_VOTE", "Seer", "vote")
        doc = StrategyKnowledgeDoc(
            doc_type="per_step_lesson",
            role="Seer",
            phase="DAY_VOTE",
            doc_version="advice-v2",
            recommended_action=advice,
            source_report_ids=sources,
            tags=["advice-v2"],
            quality_score=0.91,
            status="active",
            deidentified=True,
        )
        db.add(doc)
        db.flush()

        def snap():
            db.flush()
            return snapshot_advice(db, "next", ["Seer"], 9)

        assert snap() == {}  # A report alone cannot authorize learning.
        jobs = [
            TrackCPostGameJob(game_id=mid, status="completed", extra_metadata={"learning_status": "completed"})
            for mid in sources
        ]
        db.add(jobs[0])
        assert snap() == {}
        db.add(jobs[1])
        jobs[1].extra_metadata = {"learning_status": "blocked"}
        assert snap() == {}
        jobs[1].extra_metadata = {"learning_status": "completed"}
        jobs[1].status = "running"
        assert snap() == {}
        jobs[1].status = "completed"
        assert snap() == {}  # Missing provider evidence is not a verified source.
        for mid in sources:
            player = Player(game_id=mid, seat_no=2, name="示例", role="Seer")
            db.add(player)
            db.flush()
            db.add(AgentDecision(game_id=mid, player_id=player.id, provider="local"))
        assert snap()["Seer"]["DAY_VOTE"] == [advice]
        assert all(mid not in str(snap()) for mid in sources)
        assert snapshot_advice(db, sources[0], ["Seer"], 9) == {}
        assert snapshot_advice(db, "next", ["Villager"], 9) == {}
        for attr, value in (
            ("recommended_action", "记住7号的真实身份"),
            ("status", "candidate"),
            ("source_report_ids", sources[:1] * 2),
            ("experiment_id", "lab"),
            ("doc_type", "reflection"),
            ("visibility_scope", "postgame_only"),
            ("contains_current_game_private_info", True),
            ("max_players", 8),
            ("human_verdict", "rejected"),
        ):
            old = getattr(doc, attr)
            setattr(doc, attr, value)
            assert snap() == {}, attr
            setattr(doc, attr, old)
        reviews[1].publish_allowed = False
        assert snap() == {}
        assert doc.usage_count == 0
        # A previously approved simulation must also be excluded without editing history.
        reviews[1].publish_allowed = True
        test_player = Player(id="fake-seat", game_id=sources[1], seat_no=1, name="Test", role="Seer")
        db.add(test_player)
        db.flush()
        sample = AgentDecision(game_id=sources[1], player_id=test_player.id, provider="fake")
        db.add(sample)
        assert snap() == {}
        sample.provider = "siliconflow"
        assert snap()["Seer"]["DAY_VOTE"] == [advice]


def test_recall_context_never_sends_other_phases_or_roles():
    from backend.domains.werewolf.decision_adapter import WerewolfDecisionAdapter
    from backend.engine.models import GameState
    from backend.engine.models import Phase
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.engine.visibility import Visibility

    players = build_players(list(get_role_configuration(9)), seed=9)
    state = GameState(id="sample", players=players, phase=Phase.DAY_VOTE, day=1)
    actor = next(p for p in players if p.role.value == "Seer")
    view = Visibility().for_player(state, actor.id)
    advice = advice_for("DAY_VOTE", "Seer", "vote")
    profile = {"strategy_version": "advice-v2", "strategy_bias": {"DAY_VOTE": [advice], "DAY_SPEECH": ["不可见"]}}
    req = WerewolfDecisionAdapter().build_request(
        state, actor, view, "VOTE", agent_definition_id="sample", agent_profile=profile
    )
    assert req.knowledge_context[0]["content"] == [advice]
    assert "不可见" not in str(req)
