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
    assert "challenge-reply-v4" in doc["tags"]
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


@pytest.mark.parametrize(
    "line,eligible",
    [
        ("因为我要认真思考，所以我坚持自己的判断。", False),
        ("我坚持先听听大家，大家觉得呢？", False),
        ("二号，因为四号突然改票，我收回之前说他会投三号的判断。", True),
    ],
)
def test_track_c_requires_evidenced_dialogue_before_cross_match_dedup(line, eligible):
    from backend.eval.knowledge_abstractor import KnowledgeAbstractor
    from backend.eval.post_game import build_learning_reviews

    source = {
        "id": "ask",
        "seq": 5,
        "day": 2,
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "b", "speech": "一号，你为什么说四号会投三号？"},
    }
    decision = _decision(line, history=[source])
    score = PerStepScorer().score_all([decision], {}, [])[0]
    score.overall_score = 0.95
    report = build_learning_reviews("game", [score], [decision])[0]
    assert report.scored_steps[0].quality_signals["dialogue_quality"]["mode"] == "reply"
    assert bool(KnowledgeAbstractor().abstract_from_game([report])) == eligible


@pytest.mark.parametrize("line", ["二号，你刚才说过改票，怎么又变了？", "二号，你为什么还不表态？"])
def test_no_positive_challenge_lesson_without_a_real_citation(line):
    from backend.eval.knowledge_abstractor import KnowledgeAbstractor
    from backend.eval.post_game import build_learning_reviews

    decision = _decision(line)
    score = PerStepScorer().score_all([decision], {}, [])[0]
    score.overall_score = 0.99
    reviews = build_learning_reviews("g", [score], [decision])
    assert reviews and not KnowledgeAbstractor().abstract_from_game(reviews)
    assert score.metadata["dialogue_learning_block"] == "unanchored_challenge"


def test_evidence_screen_does_not_change_score_denominator_or_count_unknown_old_rows():
    from backend.application.analysis.contracts import DiscussionPhaseView
    from backend.eval.dialogue_summary import summarize_phase

    row = {"dialogue_quality": {"mode": "challenge", "score": 0.75}}
    summary = DiscussionPhaseView.model_validate(
        summarize_phase(
            [
                row,
                {**row, "dialogue_learning_block": None},
                {**row, "dialogue_learning_block": "unanchored_challenge"},
                {**row, "dialogue_learning_block": None, "learning_block_reason": "speech_rewritten"},
            ]
        )
    )
    assert summary.scored_turns == 3 and summary.mean_dialogue_score == 0.75
    assert summary.evidence_checked == 2 and summary.evidence_passed == 1
    assert summarize_phase([row])["evidence_checked"] == 0


def test_a_bystander_cannot_supply_a_high_scoring_reply_lesson():
    from backend.eval.knowledge_abstractor import KnowledgeAbstractor
    from backend.eval.knowledge_abstractor import lesson_documents
    from backend.eval.post_game import build_learning_reviews

    source = {
        "id": "ask",
        "seq": 5,
        "day": 2,
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "b", "speech": "三号，你凭什么说一号昨天投错了？"},
    }
    decision = _decision("因为一号昨天投错了，我坚持你的说法。", history=[source])
    score = PerStepScorer().score_all([decision], {}, [])[0]
    score.overall_score = 0.93
    assert score.metadata["dialogue_quality_v2"]["direct_answer"]
    assert "dialogue_quality" not in score.metadata
    assert "dialogue_quality_adjustment" not in score.metadata
    assert score.metadata["dialogue_learning_block"] == "indirect_mention"
    review = build_learning_reviews("g", [score], [decision])[0]
    lessons = KnowledgeAbstractor().abstract_from_review(review)
    assert lessons and not lesson_documents(lessons)


def test_reanalysis_keeps_old_version_and_counts_only_the_new_screen(isolated_analysis):
    from backend.application.analysis.repository import AnalysisRepository
    from backend.db.database import SessionLocal
    from backend.db.models import AgentDecision
    from backend.db.models import DecisionEvaluation
    from backend.db.models import Game
    from backend.db.models import Player

    decision = _decision("二号，你昨天为什么不说话？")
    game = "versioned"
    with SessionLocal.begin() as db:
        db.add(Game(id=game, status="finished"))
        db.add(Player(id="a", game_id=game, seat_no=1, name="甲", role="Villager"))
        db.add(AgentDecision(id="d1", game_id=game, player_id="a", provider="siliconflow", phase="DAY_SPEECH"))
    scores = PerStepScorer().score_all([decision], {}, [])
    repo = AnalysisRepository()
    repo.save_decision_scores(game, scores, evaluator_version="per-step-v6-dialogue-quality")
    repo.save_decision_scores(game, scores)
    repo.save_decision_scores(game, scores)
    with SessionLocal() as db:
        assert db.query(DecisionEvaluation).count() == 2
    summary = repo.get_summary(game)
    assert summary["evaluator_versions"] == {"per-step-v9-evidenced-replies": 1}
    assert summary["debate_phases"]["DAY_SPEECH"]["evidence_checked"] == 1
    assert summary["debate_phases"]["DAY_SPEECH"]["evidence_passed"] == 0


@pytest.mark.parametrize(
    "line,eligible",
    [
        ("二号，你刚才说三号的票很奇怪，具体是哪张票？", True),
        ("二号，三号，你们刚才说三号的票很奇怪，具体是哪张票？", False),
        ("三号，你刚才说二号的票很奇怪，具体是哪张票？", False),
    ],
)
def test_challenge_only_learns_when_the_addressed_speaker_owns_the_citation(line, eligible):
    source = {
        "id": "claim",
        "seq": 1,
        "day": 2,
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": "b", "speech": "三号的票很奇怪。"},
    }
    decision = _decision(line, history=[source])
    decision["observation"]["players"].append({"id": "c", "seat": 3, "name": "丙"})
    score = PerStepScorer().score_all([decision], {}, [])[0]
    assert score.metadata["dialogue_quality"]["target_count"] == 2
    assert (score.metadata["dialogue_learning_block"] is None) == eligible


def _public(seq, speaker, text):
    return {
        "id": f"public-{seq}",
        "seq": seq,
        "day": 2,
        "type": "CHAT_MESSAGE",
        "visibility": "public",
        "payload": {"actor_id": speaker, "speech": text},
    }


def test_direct_question_wins_over_later_third_person_reference_in_track_b():
    history = [_public(1, "b", "1号，你为什么改票？"), _public(2, "c", "2号，你怎么看1号的发言？")]
    d = _decision("2号，因为新证据，我才改票。", history=history)
    d["observation"]["players"].append({"id": "c", "seat": 3})
    metadata = PerStepScorer().score_all([d], {}, [])[0].metadata
    assert metadata["dialogue_quality"]["evidence_event_ids"] == ["public-1"]
    assert metadata["dialogue_quality_v2"]["evidence_event_ids"] == ["public-2"]


def test_reply_without_causal_keyword_uses_verified_ballot_not_a_similar_sounding_claim():
    question = _public(5, "b", "1号，明票显示3号投给了2号，你有证据反驳吗？")
    ballot = {
        "id": "vote",
        "seq": 3,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "c", "target_id": "b"},
    }
    for event, expected in [
        (ballot, True),
        ({**ballot, "visibility": "private"}, False),
        ({**ballot, "seq": 7}, False),
    ]:
        d = _decision("2号，3号投给了2号，没有其他证据支持他投给1号。", history=[event, question])
        d["observation"]["players"].append({"id": "c", "seat": 3})
        metadata = PerStepScorer().score_all([d], {}, [])[0].metadata
        assert metadata["dialogue_quality"]["direct_answer"] is expected
        assert not metadata["dialogue_quality_v2"]["direct_answer"]
        assert (metadata["dialogue_learning_block"] is None) is expected
        assert metadata["dialogue_quality"]["verified_ballot_ids"] == (["vote"] if expected else [])


def test_new_rubric_does_not_reward_empty_causal_markers_or_repeated_questions():
    question = _public(1, "b", "1号，你为何支持警长？")
    for reply in ["因为我很认真，所以我坚持看法。", "1号，你为何支持警长？", "因为你说支持警长，为什么支持警长？"]:
        metadata = PerStepScorer().score_all([_decision(reply, history=[question])], {}, [])[0].metadata
        assert not metadata["dialogue_quality"]["direct_answer"]
        assert metadata["dialogue_learning_block"]


def test_attributed_phrase_can_anchor_a_question_without_a_template_prefix():
    source = _public(1, "b", "我的投票是基于对3号的信任。")
    d = _decision("2号，我不确定你对3号的信任依据是什么。能否分享具体理由？", history=[source])
    d["observation"]["players"].append({"id": "c", "seat": 3})
    score = PerStepScorer().score_all([d], {}, [])[0]
    assert score.metadata["dialogue_quality"]["specific_anchor"]
    assert score.metadata["dialogue_quality"]["evidence_event_ids"] == ["public-1"]
    assert not score.metadata["dialogue_quality_v2"]["specific_anchor"]
    assert not score.metadata["dialogue_learning_block"]


def test_phase_reports_only_public_rejection_categories():
    from backend.application.analysis.contracts import DiscussionPhaseView
    from backend.eval.dialogue_summary import summarize_phase

    def sample(reason):
        return {"dialogue_quality": {"score": 0.3, "mode": "reply"}, "dialogue_learning_block": reason}

    summary = DiscussionPhaseView.model_validate(
        summarize_phase(
            [
                sample(None),
                sample("unsubstantiated_reply"),
                sample("secret value"),
                {**sample("unsubstantiated_reply"), "learning_block_reason": "fallback"},
                {"dialogue_learning_block": "indirect_mention"},
            ]
        )
    )
    assert summary.evidence_rejections == {"unsupported_reply": 1, "other": 1}
    assert summary.bystander_turns == 1
    assert summary.evidence_checked == 3 and summary.evidence_passed == 1
    assert "secret value" not in str(summary)


def test_ballot_response_needs_topic_not_merely_two_matching_seat_numbers():
    q = _public(5, "b", "1号，你认为3号信任2号吗？")
    ballot = {
        "id": "vote",
        "seq": 3,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "c", "target_id": "b"},
    }
    d = _decision("3号投给了2号。", history=[ballot, q])
    d["observation"]["players"].append({"id": "c", "seat": 3})
    m = PerStepScorer().score_all([d], {}, [])[0].metadata
    assert not m["dialogue_quality"]["direct_answer"] and m["dialogue_learning_block"]


def test_matching_seats_but_wrong_vote_direction_cannot_answer_by_ballot_alone():
    q = _public(5, "b", "1号，明票显示3号投给了2号，你有证据吗？")
    ballot = {
        "id": "vote",
        "seq": 3,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "b", "target_id": "c"},
    }
    d = _decision("2号投给了3号。", history=[ballot, q])
    d["observation"]["players"].append({"id": "c", "seat": 3})
    m = PerStepScorer().score_all([d], {}, [])[0].metadata
    assert not m["dialogue_quality"]["direct_answer"] and m["dialogue_learning_block"]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("1号，昨天你为什么没投3号？", True),
        ("1号，你昨天为什么投给了2号？", True),
        ("1号，昨天你为何没投给3号？", True),
        ("1号，昨天你为什么没投给3号警徽票？", False),
        ("1号，今天你为什么没投3号？", False),
        ("1号，如果昨天你没投给3号，会怎么样？", False),
        ("1号，你为什么信任3号？", False),
        ("1号，你说2号昨天没投给3号，依据呢？", False),
        ("1号，2号，你为什么没投给3号？", False),
    ],
)
def test_reply_can_correct_a_direct_second_person_question_by_the_actual_ballot(question, expected):
    ballot = {
        "id": "mine",
        "seq": 3,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "a", "target_id": "c"},
    }
    d = _decision("我的放逐票确实投给了3号。", history=[ballot, _public(5, "b", question)])
    d["observation"]["players"].append({"id": "c", "seat": 3})
    metadata = PerStepScorer().score_all([d], {}, [])[0].metadata
    metric = metadata["dialogue_quality"]
    assert metric["verified_ballot_ids"] == (["mine"] if expected else [])
    assert metric["direct_answer"] is expected
    assert (metadata["dialogue_learning_block"] is None) is expected


@pytest.mark.parametrize("reply", ["我投了放逐票。", "我昨天没弃票。"])
def test_participation_does_not_answer_a_question_about_the_actual_target(reply):
    vote = {
        "id": "mine",
        "seq": 3,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "a", "target_id": "b"},
    }
    d = _decision(reply, history=[vote, _public(5, "b", "1号，昨天你为什么没投2号？")])
    metadata = PerStepScorer().score_all([d], {}, [])[0].metadata
    assert not metadata["dialogue_quality"]["verified_ballot_ids"]
    assert not metadata["dialogue_quality"]["direct_answer"]
    assert metadata["dialogue_learning_block"] == "unsubstantiated_reply"


@pytest.mark.parametrize(
    "question, reply, verified",
    [
        ("昨天放逐加赛你给3号投了票，有什么理由？", "昨天放逐加赛我没有给3号投票，我投给了2号。", True),
        ("昨天加赛你投给了3号，为什么？", "我昨天加赛给二号投了票。", True),
        ("昨天首轮你给3号投了票，有什么理由？", "我昨天加赛给2号投了票。", False),
        ("昨天加赛你给3号投了票，有什么理由？", "我昨天加赛给3号投了票。", False),
        ("昨天加赛你给3号投了票，有什么理由？", "我昨天加赛没给2号投票。", False),
        ("如果昨天加赛你给3号投了票呢？", "我昨天加赛给2号投了票。", False),
        ("昨天加赛你给3号投了票，为什么？", "我打算给2号投票。", False),
    ],
)
def test_correcting_a_ballot_in_either_word_order_requires_the_same_round(question, reply, verified):
    vote = {
        "id": "first",
        "seq": 1,
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "visibility": "public",
        "payload": {"voter_id": "a", "target_id": "c"},
    }
    pk = dict(vote, id="pk", seq=2, payload={"voter_id": "a", "target_id": "b", "is_pk_vote": True})
    d = _decision(reply, history=[vote, pk, _public(5, "b", "1号，" + question)])
    d["observation"]["players"].append({"id": "c", "seat": 3})
    metric = PerStepScorer().score_all([d], {}, [])[0].metadata["dialogue_quality"]
    assert metric["verified_ballot_ids"] == (["pk"] if verified else [])
    assert metric["direct_answer"] is verified
