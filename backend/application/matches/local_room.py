"""Hand a command-line room to one browser without sharing browser or model credentials.

Only a trusted local process with write access to the game DB can issue a ticket.
There is no remote issue or transfer operation. Existing owners cannot be replaced.
"""

import hashlib
import secrets
from time import time as now

from backend.db.database import SessionLocal
from backend.db.models import GameRoom
from backend.db.transactions import write_transaction

TTL = 300
PREFIX = "pending-local:"


def _reservation(ticket: str) -> str:
    return PREFIX + hashlib.sha256(ticket.encode()).hexdigest()


def issue_invite(room_id: str) -> str | None:
    ticket = str(int(now()) + TTL) + "." + secrets.token_urlsafe(32)
    with write_transaction(SessionLocal) as db:
        pending = GameRoom.owner_id.is_(None) | GameRoom.owner_id.startswith(PREFIX)
        changed = (
            db.query(GameRoom)
            .filter(GameRoom.id == room_id, pending)
            .update({GameRoom.owner_id: _reservation(ticket)}, synchronize_session=False)
        )
    return ticket if changed == 1 else None


def accept_invite(room_id: str, ticket: str, actor_id: str) -> bool:
    if not actor_id.startswith("guest:") or len(ticket) > 72:
        return False
    try:
        expires = int(ticket.split(".", 1)[0])
    except ValueError:
        return False
    if expires <= now():
        return False
    with write_transaction(SessionLocal) as db:
        changed = (
            db.query(GameRoom)
            .filter_by(id=room_id, owner_id=_reservation(ticket))
            .update({GameRoom.owner_id: actor_id}, synchronize_session=False)
        )
    return changed == 1
