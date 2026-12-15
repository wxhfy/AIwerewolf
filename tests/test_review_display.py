from backend.eval.track_b import HTMLReviewRenderer
from backend.eval.track_b import PublishedReviewDocument


def test_review_keeps_twelve_people_and_final_grade():
    people = [
        {"rank": i, "player_name": f"村民<{i}>", "alignment": "village", "role": "Villager"} for i in range(1, 13)
    ]
    doc = PublishedReviewDocument(
        "r",
        "g",
        "rejected",
        "moderator",
        "now",
        None,
        {"players": [{"id": p["rank"], "name": p["player_name"], "alignment": "village"} for p in people]},
        {"scoreboard": people, "player_reviews": people, "winner": "wolf"},
        "",
        [],
        [],
        {"publish_allowed": False, "grade": "reject"},
    )
    html = HTMLReviewRenderer().render(doc)
    assert html.count('class="sb-row"') == 12
    assert html.count('class="pc-name"') == 12
    assert "村民&lt;12&gt;" in html
    assert "审核中" not in html and "仅供参考" in html


def test_awards_merge_by_player_id_only():
    renderer = HTMLReviewRenderer()
    first = {"player_name": "陈小玉", "player_id": "3", "mvp_type": "global_mvp"}
    second = {**first, "mvp_type": "winning_camp_mvp"}
    html = renderer._build_mvp([first, second])
    assert html.count("陈小玉") == 1 and "全局" in html and "胜方" in html
    assert renderer._build_mvp([first, {**second, "player_id": "4"}]).count("陈小玉") == 2


def test_scoreboard_separates_rank_from_confirmed_seat_even_for_identical_names():
    people = [
        {"id": "human", "name": "同名", "seat": 4, "is_ai": False},
        {"id": "ai", "name": "同名", "seat": 1, "is_ai": True},
        {"id": "legacy", "name": "旧局"},
    ]
    scores = [
        {"rank": 1, "player_id": "human", "player_name": "同名", "adjusted_final_score": 88},
        {"rank": 2, "player_id": "ai", "player_name": "同名", "adjusted_final_score": 41},
        {"rank": 3, "player_id": "legacy", "player_name": "旧局"},
    ]
    doc = PublishedReviewDocument(
        "r", "g", "approved", "moderator", "now", None, {"players": people}, {"scoreboard": scores}, "", [], [], {}
    )
    html = HTMLReviewRenderer().render(doc)
    first, second, legacy = html.split('class="sb-row"')[1:]
    assert "4 号" in first and "AI4" not in first
    assert "AI1" in second and "41.0" in second and "02" in second
    assert "sb-seat" not in legacy


def test_adjusted_zero_is_a_valid_final_score_and_mismatches_still_block():
    from backend.eval.track_b import TrackBValidator

    score = {"player_id": "p5", "final_score": 1.3, "adjusted_final_score": 0.0}
    row = {"player_id": "p5", "adjusted_final_score": 0.0}
    report = {"metadata": {"player_scores": [score]}, "scoreboard": [row]}
    check = TrackBValidator()._score_consistency
    assert not check(report, "0.0")
    del row["adjusted_final_score"]
    assert any(item.blocking for item in check(report, "0.0"))
    row["adjusted_final_score"] = 1.3
    assert any(item.issue_type == "score_mismatch" and item.blocking for item in check(report, "1.3"))
    del score["adjusted_final_score"]
    assert not check(report, "1.3")


def test_score_rounding_matches_table_to_fixed_one_at_binary_midpoints():
    renderer = HTMLReviewRenderer()
    for score, expected in ((66.25, "66.3"), (65.75, "65.8"), (0, "0.0"), (84.35, "84.3")):
        rows = [{"player_id": "a", "adjusted_final_score": score}]
        board = renderer._build_scoreboard(rows, 100, {"a": "AI1"})
        assert f'class="sb-score">{expected}</span>' in board
        card = renderer._build_player_reviews(rows, 100)
        assert f">{expected}</span>" in card
        assert f"最终得分</span><strong>{expected}</strong>" in card
