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
