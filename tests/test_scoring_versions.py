from copy import deepcopy

import pytest

from backend.eval.report_html import HTMLReviewRenderer
from backend.eval.review import LeaderboardAggregator
from backend.eval.review import MarkdownReportRenderer
from backend.eval.review import MetricsCalculator
from backend.eval.review import ReviewReportBuilder
from backend.eval.track_b import generate_published_review_document
from backend.eval.track_b import reconstruct_review_report
from backend.infrastructure.persistence import history
from backend.interfaces.http.reviews import game_review_status
from tests.test_b_full_acceptance import _full_game_state


@pytest.mark.parametrize("version", ["v3-exile-opportunity", "v4-guard-survival", None])
def test_stored_score_version_survives_reconstruction_and_display(monkeypatch, version):
    doc = generate_published_review_document(_full_game_state())
    if version:
        doc.review_report["calibration_info"]["score_version"] = version
    else:
        doc.review_report.pop("calibration_info")
    report = reconstruct_review_report(doc.review_report)
    assert report.calibration_info.get("score_version") == version
    monkeypatch.setattr(history, "get_review_reports", lambda _: doc.to_dict())
    assert game_review_status(doc.game_id)["scoreVersion"] == version
    for body in (MarkdownReportRenderer().render(report), HTMLReviewRenderer().render(doc)):
        assert (version or "未标注") in body
        assert "v5-action-evidence" not in body


def test_legacy_metrics_are_never_stamped_with_current_version():
    state = _full_game_state()
    metrics = MetricsCalculator().compute(state)
    assert metrics.metadata.pop("score_version") == "v5-action-evidence"
    assert not ReviewReportBuilder().build(state, metrics).calibration_info.get("score_version")


def test_all_leaderboards_keep_scoring_versions_separate():
    state = _full_game_state()
    metrics = MetricsCalculator().compute(state)
    legacy = deepcopy(ReviewReportBuilder().build(state, metrics))
    legacy.game_id = "older"
    legacy.calibration_info["score_version"] = "v3-exile-opportunity"
    for score in legacy.metadata["player_scores"]:
        score["adjusted_final_score"] = 0
    for board in LeaderboardAggregator().aggregate_all([metrics, legacy]).values():
        assert board.source_games == 2
        old = [r for r in board.entries if r.metadata.get("score_version") == "v3-exile-opportunity"]
        new = [r for r in board.entries if r.metadata.get("score_version") == "v5-action-evidence"]
        assert old and new and len(old) + len(new) == len(board.entries)
        assert all(r.avg_adjusted_final_score == 0 for r in old)
        assert any(r.avg_adjusted_final_score > 0 for r in new)
