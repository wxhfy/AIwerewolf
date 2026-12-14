"""The restart gate must compare persisted facts, not just a successful HTTP response."""

import subprocess

import httpx
import pytest

from scripts import compose_smoke as smoke


def test_recreate_refuses_unrelated_stack(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "moonlab")
    monkeypatch.setenv("COMPOSE_FILE", "docker-compose.yml:docker-compose.exercise.yml")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("Not the CI stack"))
    with pytest.raises(RuntimeError, match="CI"):
        smoke.recreate_ci(18080)


def test_recreate_checks_gateway_port(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "wolfci")
    monkeypatch.setenv("COMPOSE_FILE", "docker-compose.yml:docker-compose.exercise.yml")
    commands = []

    def check(cmd, **kwargs):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "127.0.0.1:9999\\n")

    monkeypatch.setattr(subprocess, "run", check)
    with pytest.raises(RuntimeError, match="port"):
        smoke.recreate_ci(18080)
    assert len(commands) == 1 and commands[0][-3:] == ["port", "nginx", "80"]


def test_recovery_proof_detects_replaced_scores_and_snapshot():
    result = {"snapshot": {"winner": "wolf"}, "latest_seq": 81}
    scores = [{"id": "score", "overall_score": 0.6}]

    def response(request):
        body = scores if request.url.path.endswith("decision-evaluations") else result
        return httpx.Response(200, json=body)

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(response)) as client:
        original = smoke.recovery_proof(client, "game")
        result["snapshot"]["winner"] = "village"
        assert original != smoke.recovery_proof(client, "game")
        result["snapshot"]["winner"] = "wolf"
        scores[0]["overall_score"] = 0.8
        assert original != smoke.recovery_proof(client, "game")
