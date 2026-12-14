"""Executable dependency rules for the game, serving and worker paths."""

import ast
from pathlib import Path


def test_import_boundaries():
    root = Path(__file__).resolve().parents[1] / "backend"
    rules = {
        ("engine", "domains", "agent_harness", "game_runtime"): (
            "fastapi",
            "starlette",
            "sqlalchemy",
            "redis",
            "confluent_kafka",
            "backend.db",
            "backend.interfaces",
            "backend.workers",
            "backend.app",
            "backend.infrastructure",
            "backend.application",
        ),
        ("application", "infrastructure", "db", "workers"): ("backend.app", "backend.interfaces"),
        ("interfaces",): ("backend.workers", "backend.app"),
    }
    errors = []
    for file in root.rglob("*.py"):
        path = file.relative_to(root)
        base = ["backend", *path.parent.parts]
        forbidden = ["backend.db.persist"]
        for layers, targets in rules.items():
            if path.parts[0] in layers:
                forbidden.extend(targets)
        if path.as_posix() == "db/persist.py":
            continue
        tree = ast.parse(file.read_text(encoding="utf8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [i.name for i in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = base[: len(base) + 1 - node.level] if node.level else []
                names = [".".join([*prefix, *([node.module] if node.module else []), i.name]) for i in node.names]
            else:
                continue
            for name in names:
                if any(name == f or name.startswith(f + ".") for f in forbidden):
                    errors.append(f"{path}:{node.lineno} imports {name}")
    assert not errors, errors


def test_application_composition_does_not_duplicate_routes():
    from fastapi import FastAPI
    from fastapi.openapi.utils import get_openapi

    from backend.app import app

    assert isinstance(app, FastAPI)
    # OpenAPI warns on duplicate operation IDs even on FastAPI versions with lazy routers.
    import warnings

    with warnings.catch_warnings():
        warnings.filterwarnings("error", message="Duplicate Operation ID.*")
        routes = get_openapi(title="contract", version="test", routes=app.routes)["paths"]
    for path in (
        "/api/rooms/{room_id}/start",
        "/api/v1/matches/{match_id}/commands",
        "/api/v1/tables/{table_id}/moves",
    ):
        assert "post" in routes[path]
    for path in (
        "/api/matches/{match_id}/stream",
        "/api/v1/matches/{match_id}/analysis",
        "/api/games/{game_id}/reviews/html",
    ):
        assert "get" in routes[path]
