from __future__ import annotations

from math import isfinite

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.responses import Response

router = APIRouter(tags=["reviews"])


@router.get("/api/games/{game_id}/reviews")
def game_reviews(game_id: str):
    """Reviewer-agent generated post-game reports (Track B)."""
    from backend.infrastructure.persistence.history import get_review_reports

    payload = get_review_reports(game_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Review not found")
    return payload


def _player_scores(payload: dict) -> list[dict]:
    # The published Track B report owns the score. The terminal roster only
    # supplies the seat and display label. No private evidence leaves this probe.
    players = {
        row["id"]: row
        for row in (payload.get("replay_bundle") or {}).get("players", [])
        if isinstance(row, dict) and isinstance(row.get("seat"), int) and row.get("id")
    }
    scores = []
    for row in (payload.get("review_report") or {}).get("scoreboard", []):
        if not isinstance(row, dict):
            continue
        player = players.get(row.get("player_id"))
        score = row.get("adjusted_final_score")
        if (
            not player
            or not isinstance(player.get("name"), str)
            or not isinstance(player.get("is_ai"), bool)
            or type(score) not in (int, float)
            or not isfinite(score)
        ):
            continue
        scores.append({"seat": player["seat"], "name": player["name"], "isAi": player["is_ai"], "score": score})
    return sorted(scores, key=lambda row: row["seat"])


@router.get("/api/games/{game_id}/reviews/status")
def game_review_status(game_id: str):
    """Lightweight readiness probe for post-game review artifacts.

    This endpoint intentionally returns 200 while a review is still being
    generated, so the frontend can poll without creating browser 404 noise.
    """
    from backend.infrastructure.persistence.history import get_review_reports

    payload = get_review_reports(game_id) or {}
    has_html = bool(payload.get("html_report") or (payload.get("review_report") and payload.get("replay_bundle")))
    has_markdown = bool(str(payload.get("markdown") or "").strip())
    return {
        "game_id": game_id,
        "status": "ready" if has_html or has_markdown else "pending",
        "hasHtml": has_html,
        "hasMarkdown": has_markdown,
        "publishAllowed": bool(payload.get("publish_allowed")),
        "grade": payload.get("grade"),
        "score": payload.get("score"),
        "publishedAt": payload.get("published_at"),
        "scoreVersion": ((payload.get("review_report") or {}).get("calibration_info") or {}).get("score_version"),
        "playerScores": _player_scores(payload),
    }


@router.get("/api/games/{game_id}/reviews/html", response_class=HTMLResponse)
def game_review_html(game_id: str):
    from dataclasses import fields

    from backend.eval.report_html import HTMLReviewRenderer
    from backend.eval.track_b import PublishedReviewDocument
    from backend.infrastructure.persistence.history import get_review_reports

    stored = get_review_reports(game_id) or {}
    payload = stored.get("html_report")
    if stored.get("review_report") and stored.get("replay_bundle"):
        # Preserve the published artifact. Render the same evidence with the current layout.
        try:
            document = PublishedReviewDocument(**{f.name: stored[f.name] for f in fields(PublishedReviewDocument)})
            payload = HTMLReviewRenderer().render(document)
        except (TypeError, KeyError, ValueError, AttributeError, IndexError):
            if not payload:
                raise HTTPException(status_code=422, detail="Unsupported report format") from None
    if payload is None:
        raise HTTPException(status_code=404, detail="HTML review not found")
    # The frontend embeds this read-only report through its same-origin API proxy.
    return HTMLResponse(payload, headers={"X-Frame-Options": "SAMEORIGIN", "Cache-Control": "private, no-store"})


@router.get("/api/games/{game_id}/reviews.md")
def game_review_markdown(game_id: str, download: bool = True):
    """Return the post-game review as raw markdown.

    Frontends embed the prettified HTML via /reviews/html; this endpoint is
    the "下载 MD" button next to it. `download=true` (default) sets the
    Content-Disposition attachment header so browsers save it as a file
    named `review-<game_id>.md`. Pass `?download=false` to inline.
    """
    from backend.infrastructure.persistence.history import get_review_markdown

    payload = get_review_markdown(game_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Markdown review not found")
    headers = {"Cache-Control": "private, no-store"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="review-{game_id}.md"'
    return Response(content=payload, media_type="text/markdown; charset=utf-8", headers=headers)


# ---------------------------------------------------------------------------
# Track C reserved endpoints — agent versions + self-evolution chain
# ---------------------------------------------------------------------------
