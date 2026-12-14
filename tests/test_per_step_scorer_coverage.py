from backend.eval.per_step_scorer import PerStepScorer


def test_generic_lifecycle_action_keeps_full_scoring_coverage() -> None:
    decision = {
        "id": "decision-1",
        "player_id": "P1",
        "player_name": "Sheriff",
        "player_role": "Villager",
        "day": 2,
        "phase": "BADGE_TRANSFER",
        "action_type": "skip",
        "raw_text": "No trustworthy successor is available.",
    }

    scores = PerStepScorer().score_all([decision], {"players": []}, [])

    assert len(scores) == 1
    assert scores[0].decision_id == "decision-1"
    assert scores[0].action_type == "skip"
    assert scores[0].scoring_tier == "deterministic_generic"
    assert scores[0].metadata == {"generic_rubric": True}


def test_vote_rubric_distinguishes_election_and_exile_for_both_sides() -> None:
    state = {
        "players": [
            {"id": "a", "alignment": "wolf", "role": "Werewolf"},
            {"id": "b", "alignment": "village", "role": "Seer"},
        ]
    }
    for actor, ally, enemy in [("a", "a", "b"), ("b", "b", "a")]:
        for phase, preferred, other in [("DAY_BADGE_ELECTION", ally, enemy), ("DAY_VOTE", enemy, ally)]:
            score, miss = [
                PerStepScorer().score_vote({"player_id": actor, "target_id": target, "phase": phase}, state)
                for target in [preferred, other]
            ]
            assert score.correctness > miss.correctness
            assert not score.alternative


def test_multiple_speeches_same_seat_and_day_have_distinct_evidence() -> None:
    from backend.eval.post_game import build_speech_acts_from_decisions

    speeches = [
        {"id": str(i), "phase": "DAY_SPEECH", "day": 1, "player_id": "p", "raw_text": message}
        for i, message in enumerate(["先听下一位。", "我是预言家，昨晚查验了三号，今天决定先听他的解释。"])
    ]
    acts = build_speech_acts_from_decisions(speeches)
    first, second = PerStepScorer().score_all(speeches, {}, acts)
    assert first.evidence != second.evidence
    assert second.correctness > first.correctness


def test_invalid_judges_do_not_count_as_neutral_votes(monkeypatch):
    from backend.eval.llm_judge import LLMJudgePanel

    judge = LLMJudgePanel(object())
    for raw in (
        "{}",
        '{"T1_score":5}',
        '{"T1_score":false,"T2_score":3}',
        '{"T1_score":NaN,"T2_score":3}',
        '{"T1_score":1,"T2_score":11}',
        '{"T1_score":-1,"T2_score":3}',
        '{"T1_score":"4","T2_score":3}',
    ):
        assert judge._parse_step_output(raw) is None
    valid = '{"T1_score":8,"T2_score":10}'
    votes = iter(["", valid, "{}", valid, '{"T1_score":2,"T2_score":4}', ""])
    monkeypatch.setattr(judge, "_call_llm", lambda *args, **kwargs: next(votes))
    assert judge.score_step_with_panel({}, {}) is None
    assert judge.score_step_with_panel({}, {}).overall == 6


def test_both_judge_tiers_use_only_the_players_observation(monkeypatch):
    from backend.eval.llm_judge import LLMJudgePanel

    prompts = []

    def record(self, system, user, **kwargs):
        prompts.append(user)
        return '{"T1_score":8,"T2_score":10}' if len(prompts) == 1 else "{}"

    monkeypatch.setattr(LLMJudgePanel, "_call_llm", record)
    d = {
        "id": "1",
        "phase": "DAY_SHERIFF_CLOSING",
        "player_id": "p",
        "player_role": "Seer",
        "action_type": "talk",
        "observation": {
            "player_id": "p",
            "public_events": [{"type": "CHAT_MESSAGE", "payload": {"speech": "可核对线索"}}],
            "players": [{"seat": 2, "role": "秘密身份"}],
            "private_events": [{"visible_to": ["other"], "payload": {"speech": "别人的私聊"}}],
        },
    }
    score = PerStepScorer(object()).score_all(
        [d],
        {"winner": "终局真相"},
        [{"decision_id": "1", "suspected_players": list("abcdef")}],
        light_llm=True,
        heavy_llm=True,
    )[0]
    assert len(prompts) == 4
    assert all(
        "可核对线索" in text and "秘密身份" not in text and "别人的私聊" not in text and "终局真相" not in text
        for text in prompts
    )
    assert score.scoring_tier == "light_llm" and score.overall_score == 0.9
    assert score.metadata["heavy_llm_unavailable"]
