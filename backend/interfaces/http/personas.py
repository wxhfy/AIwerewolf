from __future__ import annotations

from typing import Any
from typing import Dict

from fastapi import APIRouter
from fastapi import HTTPException

router = APIRouter(tags=["personas"])


@router.get("/api/personas")
def list_personas_endpoint():
    """List the persona library used to populate AI players.

    The frontend persona viewer + Track B/C tools consume this. Empty list
    when the DB hasn't been seeded yet — never raises.
    """
    try:
        from backend.db.persona_db import list_personas

        return list_personas()
    except Exception:
        return []


@router.post("/api/personas")
def create_persona(payload: Dict[str, Any]):
    """Add a new persona to the library."""
    try:
        from backend.db.persona_db import create_persona as _create

        return _create(payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.put("/api/personas/{name}")
def update_persona(name: str, payload: Dict[str, Any]):
    """Update an existing persona."""
    try:
        from backend.db.persona_db import update_persona as _update

        return _update(name, payload)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Persona '{name}' not found")


@router.delete("/api/personas/{name}")
def delete_persona(name: str):
    """Soft-delete a persona."""
    try:
        from backend.db.persona_db import update_persona as _update

        return _update(name, {"is_active": False})
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Persona '{name}' not found")
