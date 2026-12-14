from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter
from fastapi import Header
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic_core import to_json

from backend.application.matches.timeline import model_table
from backend.core import telemetry
from backend.infrastructure.messaging.match_notifications import match_notifications
from backend.infrastructure.persistence.match_feed import MatchFeedRepository

router = APIRouter(prefix="/api/matches", tags=["match-stream"])
repository = MatchFeedRepository()


@router.get("/{match_id}/events")
def list_match_events(
    match_id: str,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    status = repository.match_status(match_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Match not found")
    events = repository.list_events(match_id, after_seq=after_seq, limit=limit)
    return {
        "match_id": match_id,
        "after_seq": after_seq,
        "last_seq": events[-1]["seq"] if events else after_seq,
        "events": events,
    }


def encode_page(
    snapshots: list[dict], *, table: bool, delta: bool, previous: dict | None
) -> tuple[list[bytes], dict | None]:
    """Only share a prefix inside one authorized subscription. Reconnects always start in full."""
    frames = []
    for snapshot in snapshots:
        current = model_table(snapshot) if table else snapshot
        payload = current
        event = "snapshot"
        if table and delta and previous and current["id"] == previous["id"] and current["seq"] == previous["seq"] + 1:
            offset = len(previous["events"])
            if current["events"][:offset] == previous["events"]:
                payload = {**current, "base_seq": previous["seq"], "events": current["events"][offset:]}
                event = "delta"
        frames.append(f"id: {current['seq']}\nevent: {event}\ndata: ".encode() + to_json(payload) + b"\n\n")
        if table and delta:
            previous = current
    return frames, previous


def _read_page(match_id: str, cursor: int, moderator: bool, table: bool, delta: bool, previous: dict | None):
    status, snapshots = repository.stream_page(match_id, after_seq=cursor, moderator=moderator)
    newer = [frame for frame in snapshots if frame["seq"] > cursor]
    frames, previous = encode_page(newer, table=table, delta=delta, previous=previous)
    return status, frames, newer[-1]["seq"] if newer else cursor, previous


@router.get("/{match_id}/stream")
async def stream_match(
    request: Request,
    match_id: str,
    after_seq: int = Query(default=0, ge=0),
    moderator: bool = Query(default=False),
    table: bool = False,
    delta: bool = False,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    if await asyncio.to_thread(repository.match_status, match_id) is None:
        raise HTTPException(status_code=404, detail="Match not found")

    try:
        header_seq = int(last_event_id or 0)
    except ValueError:
        header_seq = 0
    initial_seq = max(after_seq, header_seq)

    async def generate():
        cursor = initial_seq
        previous = None
        last_heartbeat = time.monotonic()
        subscription = await match_notifications.subscribe(match_id)
        try:
            while True:
                if await request.is_disconnected():
                    return
                # Keep blocking SQL, projection and JSON encoding off the event loop.
                status, frames, cursor, previous = await asyncio.to_thread(
                    _read_page, match_id, cursor, moderator, table, delta, previous
                )
                for frame in frames:
                    yield frame
                    last_heartbeat = time.monotonic()

                if status is None:
                    return
                if status in {"finished", "completed"} and not frames:
                    yield f'event: complete\ndata: {{"match_id":"{match_id}","seq":{cursor}}}\n\n'
                    return
                if status == "failed" and not frames:
                    payload = json.dumps({"match_id": match_id, "seq": cursor, "status": "failed"})
                    yield f"event: failed\ndata: {payload}\n\n"
                    return

                if frames:
                    # Drain the durable backlog before waiting for a notification.
                    continue
                if subscription is not None:
                    try:
                        await subscription.wait(timeout=2)
                    except Exception:
                        telemetry.degraded.labels("stream").inc()
                        await subscription.close()
                        subscription = None
                else:
                    await asyncio.sleep(1)

                now = time.monotonic()
                if now - last_heartbeat >= 15:
                    yield f": heartbeat {cursor}\n\n"
                    last_heartbeat = now
        finally:
            if subscription is not None:
                await subscription.close()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "private, no-store, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
