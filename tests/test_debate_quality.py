import json
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from backend.eval.per_step_scorer import PerStepScorer


@pytest.fixture
def isolated_analysis(tmp_path):
    from backend.db.database import SessionLocal
    from backend.db.models import Base

    engine = create_engine(f"sqlite:///{tmp_path}/debate-analysis.sqlite")
    Base.metadata.create_all(engine)
    original = SessionLocal.kw["bind"]
    SessionLocal.configure(bind=engine)
    try:
        yield
    finally:
        SessionLocal.configure(bind=original)
        engine.dispose()


def _decision(text, *, actor="a", history=()):
    return {
        "id": "d1",
        "player_id": actor,
        "player_name": "甲",
        "player_role": "Villager",
        "day": 2,
        "phase": "DAY_SPEECH",
        "action_type": "talk",
        "raw_text": text,
        "observation": {
            "player_id": actor,
            "players": [
                {"id": "a", "seat": 1, "name": "甲"},
                {"id": "b", "seat": 2, "name": "乙"},
            ],
            "public_events": list(history),
        },
    }


def test_targeted_question_is_quantified_and_carries_cited_public_event():
    source = {
        "id": "event-b",
        "seq": 8,
        "day": 2,
        "phase": "DAY_SPEECH",
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "b", "speech": "我刚才说这轮会投三号，因为昨天他带票。"},
    }
    score = PerStepScorer().score_all(
        [_decision("二号，你刚才说这轮会投三号，为什么现在改成投四号？", actor="a", history=[source])],
        {},
        [],
    )[0]
    metric = score.metadata["dialogue_quality"]
    assert metric["mode"] == "challenge"
    assert metric["score"] >= 0.7
    assert metric["evidence_event_ids"] == ["event-b"]


def test_direct_reply_is_scored_for_relevance_and_update():
    source = {
        "id": "event-b",
        "seq": 10,
        "day": 2,
        "phase": "DAY_SPEECH",
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "a", "speech": "二号，你说我跟票，可我上一轮投的是三号。你怎么看这张票？"},
    }
    score = PerStepScorer().score_all(
        [_decision("我刚才看错了，你投的是三号，这点我收回；但你对四号的判断还没解释。", actor="b", history=[source])],
        {},
        [],
    )[0]
    metric = score.metadata["dialogue_quality"]
    assert metric["mode"] == "reply"
    assert metric["score"] >= 0.65
    assert metric["evidence_event_ids"] == ["event-b"]


def test_unrelated_speech_does_not_receive_dialogue_bonus():
    score = PerStepScorer().score_all([_decision("今天我想先听听大家的看法。")], {}, [])[0]
    assert "dialogue_quality" not in score.metadata


def test_old_day_question_does_not_count_as_current_reply():
    old_question = {
        "id": "event-old",
        "seq": 1,
        "day": 1,
        "phase": "DAY_SPEECH",
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "a", "speech": "二号，你为什么改口？"},
    }
    score = PerStepScorer().score_all(
        [_decision("我坚持昨天的判断，今天再看新票型。", actor="b", history=[old_question])],
        {},
        [],
    )[0]
    assert "dialogue_quality" not in score.metadata


def test_vote_phase_never_receives_dialogue_quality():
    decision = {**_decision("二号，你刚才说过投三号，为什么改成四号？"), "phase": "DAY_VOTE"}
    score = PerStepScorer().score_all([decision], {}, [])[0]
    assert "dialogue_quality" not in score.metadata


def test_dialogue_adjustment_survives_light_llm_score_for_track_c(monkeypatch):
    from backend.eval.post_game import build_learning_reviews

    source = {
        "id": "event-b",
        "seq": 8,
        "day": 2,
        "phase": "DAY_SPEECH",
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "b", "speech": "我刚才说这轮会投三号，因为昨天他带票。"},
    }
    decision = _decision("二号，你刚才说这轮会投三号，为什么现在改成投四号？", actor="a", history=[source])

    def light_score(self, score, decision, context):
        del self, decision, context
        score.light_llm_score = 0.5
        score.scoring_tier = "light_llm"
        return score

    monkeypatch.setattr(PerStepScorer, "score_with_light_llm", light_score)
    score = PerStepScorer(llm_client=object()).score_all([decision], {}, [], light_llm=True)[0]
    assert score.overall_score == round(0.5 + score.metadata["dialogue_quality_adjustment"], 3)
    report = build_learning_reviews("game-1", [score], [decision])[0]
    assert report.scored_steps[0].step_score == score.overall_score


def test_loaded_skill_and_dialogue_signal_reach_track_c_learning_reviews():
    from backend.eval.post_game import build_learning_reviews

    decision = _decision("二号，你刚才说过今天投三号，为什么现在改口投四号？", actor="a")
    decision["metadata"] = {"harness_loaded_skills": ["werewolf.challenge_and_reply"]}
    score = PerStepScorer().score_all([decision], {}, [])[0]
    report = build_learning_reviews("game-1", [score], [decision])[0]
    step = report.scored_steps[0]
    assert step.loaded_skills == ["werewolf.challenge_and_reply"]
    assert step.quality_signals["dialogue_quality"]["mode"] == "challenge"
    assert step.step_score == score.overall_score
    from backend.eval.knowledge_abstractor import KnowledgeAbstractor

    lesson = KnowledgeAbstractor().abstract_from_review(report)[0]
    doc = lesson.to_pg_dict()
    assert "challenge-reply-v2" in doc["tags"]
    assert "skill:werewolf.challenge_and_reply" in doc["tags"]
    assert "对话评分" in doc["evidence_summary"]
    assert "二号，你刚才" not in doc["evidence_summary"]


def test_challenge_skill_is_available_only_for_public_discussion_by_default():
    from backend.agent_harness import ActionSelection
    from backend.agent_harness import AgentHarness
    from backend.agent_harness import HarnessStep
    from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
    from backend.domains.werewolf.capabilities import build_skill_registry
    from backend.domains.werewolf.decision_adapter import WerewolfDecisionAdapter
    from backend.engine.models import GameState
    from backend.engine.models import Phase
    from backend.engine.rules import build_players
    from backend.engine.rules import get_role_configuration
    from backend.engine.visibility import Visibility

    players = build_players(list(get_role_configuration(9)), seed=29)
    state = GameState(id="skill-scope", players=players, phase=Phase.DAY_SPEECH, day=2)
    actor = players[0]
    adapter = WerewolfDecisionAdapter()
    talk = adapter.build_request(
        state, actor, Visibility().for_player(state, actor.id), "TALK", agent_definition_id="test"
    )
    talk_without_skill = adapter.build_request(
        state,
        actor,
        Visibility().for_player(state, actor.id),
        "TALK",
        agent_definition_id="test",
        agent_profile={"challenge_skill_enabled": False},
    )
    night = adapter.build_request(
        state, actor, Visibility().for_player(state, actor.id), "DIVINE", agent_definition_id="test"
    )
    last_words = adapter.build_request(
        state, actor, Visibility().for_player(state, actor.id), "LAST_WORDS", agent_definition_id="test"
    )
    registry = build_skill_registry()
    agentic_scope = {}
    for enabled in (True, False):
        agentic_scope[enabled] = adapter.build_request(
            state,
            actor,
            Visibility().for_player(state, actor.id),
            "TALK",
            agent_definition_id="test",
            agent_profile={"harness_mode": "agentic", "challenge_skill_enabled": enabled},
        )
    assert agentic_scope[True].skill_scope - agentic_scope[False].skill_scope == {CHALLENGE_SKILL}
    assert agentic_scope[False].skill_scope
    assert agentic_scope[True].budget == agentic_scope[False].budget
    assert "challenge_skill_enabled" not in agentic_scope[False].agent_profile

    assert CHALLENGE_SKILL in talk.skill_scope
    assert CHALLENGE_SKILL not in talk_without_skill.skill_scope
    assert talk_without_skill.budget.max_skill_loads == 0
    assert talk.budget.max_skill_loads == 1 and talk.budget.max_steps > 1
    assert CHALLENGE_SKILL in {item.name for item in registry.catalog(talk)}
    assert CHALLENGE_SKILL not in night.skill_scope
    assert CHALLENGE_SKILL not in {item.name for item in registry.catalog(night)}
    assert CHALLENGE_SKILL not in last_words.skill_scope
    assert last_words.budget.max_skill_loads == 0

    class Planner:
        def next_step(self, request, context):
            del request
            return (
                HarnessStep.load_skill(CHALLENGE_SKILL)
                if not context.loaded_skills
                else HarnessStep.select_action(
                    ActionSelection(option_id="talk", response={"speech": "我先把这条票型说清楚。"})
                )
            )

    result = AgentHarness(Planner(), skills=registry).run(talk)
    decision = adapter.to_engine_decisions(actor, talk, result)[0]
    assert decision.metadata["harness_loaded_skills"] == [CHALLENGE_SKILL]

    from backend.domains.werewolf.planner import LLMActionPlanner

    class Model:
        model = "test-model"
        provider = "test-provider"
        supports_tool_calling = True

        def __init__(self):
            self.calls = 0

        def chat_sync(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                assert any(item["function"]["name"] == "load_skill" for item in kwargs["tools"])
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "load-1",
                                        "function": {
                                            "name": "load_skill",
                                            "arguments": '{"name":"werewolf.challenge_and_reply"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {},
                }
            assert "A challenge should identify one speaker" in messages[1]["content"]
            return {
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "submit-1",
                                    "function": {
                                        "name": "submit_action",
                                        "arguments": '{"option_id":"talk","response":{"speech":"我先把三号的公开票型说清楚，再请他解释前后变化。"},"reasoning":"回应桌面分歧"}',
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {},
            }

    model = Model()
    result = AgentHarness(LLMActionPlanner(model), skills=registry).run(talk)
    assert result.status == "completed"
    assert result.loaded_skills == (CHALLENGE_SKILL,)
    assert model.calls == 2

    class JsonOnlyModel:
        model = "json-model"
        provider = "test-provider"
        supports_tool_calling = False

        def __init__(self):
            self.calls = 0

        def chat_sync(self, messages, **kwargs):
            self.calls += 1
            assert "A challenge should identify one speaker" in messages[0]["content"]
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "option_id": "talk",
                                    "response": {"speech": "我想核对三号的上一轮票型，为什么今天改了目标？"},
                                    "reasoning": "追问公开票型",
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ],
                "usage": {},
            }

    json_model = JsonOnlyModel()
    json_result = AgentHarness(LLMActionPlanner(json_model), skills=registry).run(talk)
    assert json_result.status == "completed"
    assert json_result.loaded_skills == (CHALLENGE_SKILL,)
    assert json_model.calls == 1


def test_track_b_summary_exposes_skill_and_debate_metrics(isolated_analysis):
    from backend.application.analysis.contracts import MatchAnalysisResponse
    from backend.application.analysis.repository import AnalysisRepository
    from backend.db.database import SessionLocal
    from backend.db.models import AgentDecision
    from backend.db.models import DecisionEvaluation
    from backend.db.models import Game
    from backend.db.models import Player

    game_id = str(uuid4())
    with SessionLocal.begin() as db:
        db.add(Game(id=game_id, status="finished"))
        for index, (mode, score, loaded) in enumerate(
            [("challenge", 0.8, ["werewolf.challenge_and_reply"]), ("reply", 0.6, [])]
        ):
            player_id = str(uuid4())
            decision_id = str(uuid4())
            db.add(Player(id=player_id, game_id=game_id, seat_no=index + 1, name=f"玩家{index + 1}", role="Villager"))
            db.add(
                AgentDecision(
                    id=decision_id,
                    game_id=game_id,
                    player_id=player_id,
                    provider="siliconflow",
                    phase="DAY_SPEECH",
                )
            )
            db.add(
                DecisionEvaluation(
                    game_id=game_id,
                    decision_id=decision_id,
                    player_id=player_id,
                    phase="DAY_SPEECH" if index == 0 else "DAY_BADGE_SPEECH",
                    action_type="talk",
                    evaluator_version="per-step-v5-dialogue-quality",
                    scoring_tier="deterministic",
                    overall_score=score,
                    extra_metadata={
                        "dialogue_quality": {"rubric": "challenge-reply-v1", "mode": mode, "score": score},
                        "loaded_skills": loaded,
                    },
                )
            )
    summary = MatchAnalysisResponse.model_validate(AnalysisRepository().get_summary(game_id)).model_dump()
    phases = summary["debate_phases"]
    assert phases["DAY_SPEECH"]["skill_loads"] == 1
    assert phases["DAY_SPEECH"]["mean_challenge_score"] == 0.8
    assert phases["DAY_SPEECH"]["mean_reply_score"] is None
    assert phases["DAY_BADGE_SPEECH"]["mean_reply_score"] == 0.6
    assert phases["DAY_BADGE_SPEECH"]["scoring_coverage"] == 1
    assert phases["DAY_PK_SPEECH"]["speech_turns"] == 0
    assert phases["DAY_PK_SPEECH"]["scoring_coverage"] is None
    metrics = summary["debate_quality"]
    assert metrics == {
        "scored_turns": 2,
        "challenges": 1,
        "replies": 1,
        "anchored_challenges": 0,
        "direct_replies": 0,
        "updated_replies": 0,
        "mean_score": 0.7,
        "mean_challenge_score": 0.8,
        "mean_reply_score": 0.6,
        "challenge_skill_loads": 1,
        "skill_scored_turns": 1,
        "skill_mean_score": 0.8,
        "other_dialogue_mean_score": 0.6,
    }


@pytest.mark.parametrize(("label", "seat", "other_seat"), [("十一号", 11, 1), ("十二号", 12, 2), ("１２号", 12, 2)])
def test_double_digit_challenge_is_not_a_reply_for_the_single_digit_seat(label, seat, other_seat):
    from backend.eval.dialogue_quality import score_public_dialogue

    question = {
        "id": "question",
        "type": "CHAT_MESSAGE",
        "seq": 7,
        "day": 2,
        "visibility": "public",
        "payload": {"actor_id": "a", "speech": f"{label}，你为什么改票？"},
    }
    for current, expected in [(seat, True), (other_seat, False)]:
        reply = _decision("我坚持这个选择。", actor="b", history=[question])
        reply["observation"]["players"][1]["seat"] = current
        metric = score_public_dialogue(reply)
        assert bool(metric and metric["mode"] == "reply") is expected


def test_retracted_question_is_no_longer_an_open_challenge():
    from backend.eval.dialogue_quality import score_public_dialogue

    history = [
        {
            "id": f"event-{seq}",
            "seq": seq,
            "day": 2,
            "type": "CHAT_MESSAGE",
            "visibility": "public",
            "payload": {"actor_id": "a", "speech": text},
        }
        for seq, text in [(1, "二号，你为什么改变判断？"), (2, "我收回刚才的问题，我看错了。")]
    ]
    assert score_public_dialogue(_decision("今天先看票型。", actor="b", history=history)) is None
