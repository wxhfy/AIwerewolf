"""Exercise the desktop launcher without a model account or a real browser."""

import os
import re
import sys
from functools import partial
from types import SimpleNamespace
from urllib.parse import parse_qs
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.application.matches.repository import MatchJobRepository
from backend.application.matches.rooms import catalog
from scripts import siliconflow_match as launcher
from scripts import view_local_room as viewer

WEB = "http://127.0.0.1:3001"


@pytest.fixture
def local_launcher(monkeypatch):
    monkeypatch.setenv("SILICONFLOW_API_KEY", "fake-test-only")
    monkeypatch.setattr(launcher, "CONFIG", {"provider": "fake", "model": "fake-llm", "base_url": WEB})

    def probe(request):
        assert str(request.url) == WEB + "/chat/completions"
        return httpx.Response(200, json={"choices": [{"message": {"content": "好"}}]})

    client = partial(httpx.Client, transport=httpx.MockTransport(probe))
    monkeypatch.setattr(launcher, "httpx", SimpleNamespace(Client=client, HTTPStatusError=httpx.HTTPStatusError))


def test_local_match_reopen_and_bind_once(local_launcher, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["siliconflow_match", "--players", "7", "--seed", "7", "--no-open"])
    monkeypatch.setattr(launcher, "configure", lambda: None)  # Preserve the test-only fake provider.
    monkeypatch.setattr(launcher.logging, "disable", lambda level: None)
    launcher.main()
    assert "SILICONFLOW_API_KEY" not in os.environ
    output = capsys.readouterr().out
    room = re.search(r"/room/([\w-]+)/play", output)[1]
    game = catalog.get_room(room).current_game_id
    assert f"scripts.view_local_room {room} --port 3001" in output
    assert f"/games/{game}/report" in output
    job = MatchJobRepository().get_by_game_id(game)
    assert job["attempts"] == 1 and job["status"] == "completed"
    urls = []
    monkeypatch.setattr(viewer.webbrowser, "open", lambda url: urls.append(url) or True)
    monkeypatch.setattr(sys, "argv", ["view_local_room", room])
    viewer.main()
    viewer.main()
    stale, current = (parse_qs(urlsplit(url).fragment)["local"][0] for url in urls)
    output += capsys.readouterr().out
    assert "fake-test-only" not in output and stale not in output and current not in output
    with TestClient(app) as client, TestClient(app) as other:
        assert client.post("/api/v1/local-view", json={"room": room, "ticket": stale}).status_code == 404
        invite = {"room": room, "ticket": current}
        assert client.post("/api/v1/local-view", json=invite).status_code == 200
        viewer.main()
        assert urls[-1] == f"{WEB}/room/{room}/play?mode=ai"
        assert other.post("/api/v1/local-view", json=invite).status_code == 404
        report = f"/api/games/{game}/reviews"
        assert client.get(report).json()["html_report"]
        assert other.get(report).status_code == 404


def test_browser_failure_closes_only_the_claimed_attempt(local_launcher, monkeypatch, capsys):
    monkeypatch.setenv("MATCH_LEASE_SECONDS", "42")
    claims = []
    failures = []
    claim, fail = MatchJobRepository.claim_game, MatchJobRepository.fail

    def record_claim(self, *args, **kwargs):
        job = claim(self, *args, **kwargs)
        claims.append((job, kwargs.get("lease_seconds")))
        return job

    def record_failure(self, *args, **kwargs):
        failures.append(kwargs.get("attempt"))
        return fail(self, *args, **kwargs)

    def unavailable(url):
        assert "SILICONFLOW_API_KEY" not in os.environ
        return False

    monkeypatch.setattr(MatchJobRepository, "claim_game", record_claim)
    monkeypatch.setattr(MatchJobRepository, "fail", record_failure)
    monkeypatch.setattr(viewer.webbrowser, "open", unavailable)
    with pytest.raises(SystemExit, match="浏览器"):
        launcher.run_one(WEB, 7, 7, True)
    job, lease = claims[0]
    assert MatchJobRepository().get_by_game_id(job.game_id)["status"] == "failed"
    assert failures == [job.attempts]
    assert lease == 42
    assert "#local=" not in capsys.readouterr().out


def test_local_viewer_rejects_unknown_room(monkeypatch):
    monkeypatch.setattr(viewer.webbrowser, "open", lambda url: pytest.fail("unexpected browser"))
    monkeypatch.setattr(sys, "argv", ["view_local_room", str(uuid4())])
    with pytest.raises(SystemExit, match="房间"):
        viewer.main()


def test_local_commands_reject_nonlocal_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/db")
    monkeypatch.setattr(sys, "argv", ["view_local_room", str(uuid4())])
    with pytest.raises(SystemExit, match="SQLite"):
        viewer.main()
    with pytest.raises(SystemExit, match="SQLite"):
        launcher.run_one(WEB, 7, 7, False)
