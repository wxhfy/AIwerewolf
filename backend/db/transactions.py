"""Serialize read/modify/write operations when SELECT FOR UPDATE is unavailable."""

from contextlib import contextmanager

from sqlalchemy import text


@contextmanager
def write_transaction(session_factory):
    with session_factory() as db, db.begin():
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        yield db
