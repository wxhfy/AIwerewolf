"""Mixed quick tables use the real planner / harness with a stubbed HTTP transports."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.application.matches import table_service
from backend.db.database import SessionLocal
from backend.db.models import TableSession

ROOT = "/api/v1/tables"
SETUP = {"mode": "play", "role": "Seer", "model_opponent": True}
ANSWER = "我先投3号，他只问别人不肯说自己怀疑谁，我想听他正面解释。"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("AIWEREWOLF_TABLE_MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    monkeypatch.delenv("AIWEREWOLF_TABLE_MODEL_PORT", raising=False)
    monkeypatch.delenv("AIWEREWOLF_TABLE_MODEL", raising=False)
    monkeypatch.setattr(table_service.secrets, "randbits", lambda _: 0)
    with TestClient(app) as browser:
        yield browser


def enable(monkeypatch):
    monkeypatch.setenv("AIWEREWOLF_TABLE_MODEL_PORT", "18088")
    monkeypatch.setenv("AIWEREWOLF_TABLE_MODEL", "test-model")


def snapshot(client, path):
    response = client.get(path + "/stream")
    assert response.status_code == 200
    return json.loads(response.text.split("data: ")[1])


def create(client):
    result = client.post(ROOT, json=SETUP)
    assert result.status_code == 201, result.text
    return ROOT + "/" + result.json()["id"]


def advance(client, path, option=None):
    table = snapshot(client, path)
    choice = option or table["prompt"]["options"][0]["id"]
    step = {"revision": table["revision"], "option": choice}
    if choice == "talk":
        step["speech"] = "我也想问问3号，为什么不说自己怀疑谁？"
    url = path + "/moves"
    confirmed = client.post(url, json=step)
    assert confirmed.status_code == 200, confirmed.text
    assert client.post(url, json=step).json() == confirmed.json()
    after = snapshot(client, path)
    assert after["events"][: len(table["events"])] == table["events"]
    return after


def test_opt_in_and_reject_browser_overrides(client, monkeypatch):
    assert client.get(ROOT + "/capabilities").json() == {"model_opponent": False}
    assert client.post(ROOT, json=SETUP).status_code == 503
    enable(monkeypatch)
    assert client.get(ROOT + "/capabilities").json() == {"model_opponent": True}
    for change in (
        {"mode": "watch", "role": None},
        {"model_opponent": "true"},
        {"base_url": "localhost"},
        {"model_log": []},
    ):
        assert client.post(ROOT, json={**SETUP, **change}).status_code == 422
    ordinary = client.post(ROOT, json={"mode": "watch"}).json()["id"]
    assert snapshot(client, ROOT + "/" + ordinary)["model_opponent"] is None
    monkeypatch.setenv("AIWEREWOLF_TABLE_MODEL_PORT", "1234/other")
    assert client.get(ROOT + "/capabilities").json() == {"model_opponent": False}


def completion(option, speech=""):
    action = {"option_id": option, "response": {"speech": speech} if speech else {}, "reasoning": "PRIVATE_REASON"}
    return httpx.Response(
        200, json={"model": "Qwen/Qwen2.5-7B-Instruct", "choices": [{"message": {"content": json.dumps(action)}}]}
    )


def test_exchange_replay_and_visible_information(client, monkeypatch):
    enable(monkeypatch)
    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-credential")
    calls = []

    def provider(self, request):
        calls.append(request)
        return completion("talk", ANSWER) if len(calls) == 2 else completion("vote:3")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    path = create(client)
    assert TestClient(app).post(path + "/moves", json={"revision": 0, "option": "divine:2"}).status_code == 404
    assert client.post(path + "/moves", json={"revision": 0, "option": "bogus"}).status_code == 422
    for _ in range(3):
        table = advance(client, path)
    assert table["prompt"]["kind"] == "TALK"
    assert len(calls) == 1
    table = advance(client, path, "ask:2")
    assert table["events"][-2]["addressed"] == 2
    assert table["events"][-1]["text"] == ANSWER
    assert table["events"][-1]["actor"] == 2
    assert "pledge" not in table["events"][-1]
    assert "retort" not in table["events"][-1]
    assert len(calls) == 2
    for request in calls:
        assert str(request.url) == "http://127.0.0.1:18088/v1/chat/completions"
        assert "authorization" not in request.headers
        payload = json.loads(request.content)
        assert payload["model"] == "test-model"
        content = payload["messages"][-1]["content"]
        assert "seer_result" not in content
        context = json.loads(content.split("\n", 1)[1])["decision_context"]
        assert context["identity"]["seat"] == 2
        assert "Hunter" in str(context["identity"])
    assert "你今天打算投谁" in json.loads(calls[1].content)["messages"][-1]["content"]
    with SessionLocal() as db:
        row = db.get(TableSession, path.rsplit("/", 1)[1])
        data = str(row.setup)
        assert ANSWER in data and "PRIVATE_REASON" not in data and "test-model" not in data
        assert "lease" not in data
        assert len(row.moves) == table["revision"]
    monkeypatch.delenv("AIWEREWOLF_TABLE_MODEL_PORT")
    for _ in range(60):
        if table["winner"]:
            break
        table = advance(client, path)
    assert table["winner"] and table["model_opponent"]["fallbacks"] > 0
    assert table["model_opponent"]["decisions"] >= 1
    assert len(calls) == 2
    assert "model_log" not in str(table) and "PRIVATE_REASON" not in str(table)

    # A paired continuation replays the confirmed model seat only up to the ballot.
    # Neither route can spend another model call or append to its ledger.
    enable(monkeypatch)
    votes = [e for e in table["events"] if e["kind"] == "vote" and e["phase"] == "DAY_VOTE"]
    vote = votes[0]
    target = next(v["actor"] for v in votes if v["actor"] not in {vote["actor"], vote["target"]})
    row_id = path.rsplit("/", 1)[1]
    with SessionLocal() as db:
        before = db.get(TableSession, row_id)
    result = client.post(path + "/branches", json={"vote_seq": vote["seq"], "target": target})
    assert result.status_code == 200
    assert len(calls) == 2 and "model_log" not in result.text and "PRIVATE_REASON" not in result.text
    plan = {"path": "control", "edits": []}
    edit = {"vote_seq": vote["seq"], "target": target, "night_plan": plan}
    preview = client.post(path + "/branches", json=edit).json()
    choice = preview["control"]["night_choices"][0]
    option = next(o for o in choice["options"] if o != choice["base"])
    plan["explore"] = {"day": choice["day"], "seat": choice["seat"], "round": "night"}
    options = client.post(path + "/branches", json=edit)
    assert options.status_code == 200 and options.json()["control"]["alternatives"]
    assert len(calls) == 2 and "model_log" not in options.text and "PRIVATE_REASON" not in options.text
    del plan["explore"]
    plan["edits"].append({"day": choice["day"], "seat": choice["seat"], "option": option})
    replay = client.post(path + "/branches", json=edit)
    assert replay.status_code == 200 and replay.json()["control"]["winner"]
    assert len(calls) == 2 and "model_log" not in replay.text and "PRIVATE_REASON" not in replay.text
    with SessionLocal() as db:
        after = db.get(TableSession, row_id)
        assert (after.setup, after.moves, after.projection) == (before.setup, before.moves, before.projection)


def test_only_one_worker_infers_and_failure_is_stable(client, monkeypatch):
    enable(monkeypatch)
    entered, done = Event(), Event()
    calls = []

    def unavailable(self, request):
        calls.append(request)
        entered.set()
        done.wait(3)
        raise httpx.ReadTimeout("PRIVATE_ERROR")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unavailable)
    path = create(client)
    advance(client, path)
    table = advance(client, path)
    step = {"revision": table["revision"], "option": table["prompt"]["options"][0]["id"]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(client.post, path + "/moves", json=step)
        try:
            assert entered.wait(2)
            assert client.post(path + "/moves", json=step).status_code == 409
            assert snapshot(client, path) == table
        finally:
            done.set()
        assert job.result().status_code == 200
    assert client.post(path + "/moves", json=step).status_code == 200
    assert client.post(path + "/moves", json={**step, "option": "bogus"}).status_code == 409
    table = snapshot(client, path)
    assert len(calls) == 1
    assert table["model_opponent"] == {"seat": 2, "decisions": 0, "fallbacks": 1}
    assert "PRIVATE_ERROR" not in str(table)
    assert advance(client, path, "ask:2")["model_opponent"]["fallbacks"] == 2
    assert len(calls) == 2


def test_expired_lease_can_be_reclaimed_but_stale_worker_cannot_commit(client, monkeypatch):
    enable(monkeypatch)
    path = create(client)
    row_id = path.rsplit("/", 1)[1]
    advance(client, path)
    table = advance(client, path)
    calls = []

    def replace_lease(self, request):
        calls.append(request)
        if len(calls) == 1:
            with SessionLocal.begin() as db:
                row = db.get(TableSession, row_id)
                row.setup = {**row.setup, "lease": "another-worker", "lease_until": 1}
        return completion("vote:9")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", replace_lease)
    step = {"revision": table["revision"], "option": "vote:3"}
    assert client.post(path + "/moves", json=step).status_code == 409
    assert snapshot(client, path) == table
    after = advance(client, path)
    assert len(calls) == 2
    assert after["model_opponent"] == {"seat": 2, "decisions": 1, "fallbacks": 0}
    assert any(event["kind"] == "vote" and event["actor"] == 2 and event["target"] == 9 for event in after["events"])


def test_illegal_vote_and_budget_exhaustion_degrade_to_local(client, monkeypatch):
    from backend.application.matches import table_opponent

    enable(monkeypatch)
    monkeypatch.setattr(table_opponent, "_MAX_DECISIONS", 1)
    requests = []

    def invalid(self, request):
        requests.append(request)
        return completion("vote:33")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", invalid)
    path = create(client)
    for _ in range(3):
        after = advance(client, path)
    assert after["model_opponent"] == {"seat": 2, "decisions": 0, "fallbacks": 1}
    assert all(event["target"] != 33 for event in after["events"])
    count = len(requests)
    assert 1 <= count <= 2
    after = advance(client, path, "ask:2")
    assert len(requests) == count
    assert after["model_opponent"] == {"seat": 2, "decisions": 0, "fallbacks": 2}


def test_free_challenge_includes_recipient_without_changing_human_speech(client, monkeypatch):
    enable(monkeypatch)
    calls = []

    def provider(self, request):
        calls.append(request)
        return completion("vote:3") if len(calls) == 1 else completion("talk", ANSWER)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    path = create(client)
    for _ in range(3):
        table = advance(client, path)
    question = "你打算投谁？"
    step = {"revision": table["revision"], "option": "press:2", "speech": question}
    assert client.post(path + "/moves", json=step).status_code == 200
    table = snapshot(client, path)
    assert table["events"][-2]["text"] == question
    assert table["events"][-2]["addressed"] == 2
    messages = json.loads(calls[1].content)["messages"]
    wire = json.loads(messages[-1]["content"].split("\n", 1)[1])
    assert question in wire["reply_to"]["text"]


def test_model_actions_replay_with_correct_origin_and_no_inference(client, monkeypatch):
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import Phase

    enable(monkeypatch)
    calls = []

    def provider(self, request):
        calls.append(request)
        return completion("talk", ANSWER) if len(calls) == 1 else completion("vote:3")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    log = []
    for _ in range(2):
        game = QuickTable(0, 9, "play", "Seer", [], model_log=log)
        speaker = game.state.player("2")
        game.state.day = 1
        game.state.phase = Phase.DAY_SPEECH
        talk = game._ask(speaker, "TALK")
        assert talk.speech == ANSWER
        game.state.phase = Phase.DAY_VOTE
        vote = game._ask(speaker, "VOTE")
        assert vote.target_id == "3"
        for result in (talk, vote):
            assert result.metadata["source"] == "agent_harness"
            assert result.metadata["model_backed"]
            assert not result.metadata["fallback_used"]
        assert len(calls) == 2


def enable_cloud(monkeypatch):
    monkeypatch.setenv("AIWEREWOLF_TABLE_MODEL_PROVIDER", "siliconflow")
    monkeypatch.setenv("AIWEREWOLF_TABLE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-credential")


def test_cloud_requires_explicit_exclusive_configuration(client, monkeypatch):
    enable_cloud(monkeypatch)
    assert client.get(ROOT + "/capabilities").json() == {"model_opponent": True}
    for key, value in (
        ("AIWEREWOLF_TABLE_MODEL_PROVIDER", ""),
        ("AIWEREWOLF_TABLE_MODEL_PROVIDER", "unknown"),
        ("AIWEREWOLF_TABLE_MODEL_PORT", "18088"),
        ("AIWEREWOLF_TABLE_MODEL", "other-model"),
        ("SILICONFLOW_API_KEY", "  "),
    ):
        with monkeypatch.context() as patch:
            patch.setenv(key, value)
            assert client.get(ROOT + "/capabilities").json() == {"model_opponent": False}
            assert client.post(ROOT, json=SETUP).status_code == 503
    for field in ("provider", "model", "api_key"):
        assert client.post(ROOT, json={**SETUP, field: "override"}).status_code == 422


def test_cloud_fixed_destination_and_replay_after_removing_credentials(client, monkeypatch):
    enable_cloud(monkeypatch)
    monkeypatch.setenv("SILICONFLOW_BASE_URL", "https://invalid.example")
    monkeypatch.setenv("HTTPS_PROXY", "invalid-proxy-url")
    calls = []

    async def provider(self, request):
        calls.append(request)
        return completion("vote:3") if len(calls) == 1 else completion("talk", ANSWER)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider)
    path = create(client)
    for _ in range(3):
        advance(client, path)
    table = advance(client, path, "ask:2")
    assert table["model_opponent"] == {"seat": 2, "decisions": 2, "fallbacks": 0}
    assert table["events"][-1]["text"] == ANSWER
    for req in calls:
        assert str(req.url) == "https://api.siliconflow.cn/v1/chat/completions"
        assert req.headers["authorization"] == "Bearer fixture-credential"
        body = json.loads(req.content)
        assert body["model"] == "Qwen/Qwen2.5-7B-Instruct"
        assert "response_format" not in body and "tools" not in body
        assert "fixture-credential" not in str(body) and "seer_result" not in str(body)
        assert 0 < req.extensions["timeout"]["read"] <= 11
    with SessionLocal() as db:
        row = db.get(TableSession, path.rsplit("/", 1)[1])
        assert [m["provider"] for m in row.setup["model_log"]] == ["siliconflow", "siliconflow"]
        for hidden in ("PRIVATE_REASON", "fixture-credential", "api.siliconflow.cn", "invalid.example"):
            assert hidden not in str((row.setup, row.projection, row.moves, table))
    monkeypatch.delenv("SILICONFLOW_API_KEY")
    table = advance(client, path, "talk")
    assert table["model_opponent"]["decisions"] == 2
    assert table["model_opponent"]["fallbacks"] >= 1
    assert len(calls) == 2


@pytest.mark.parametrize("failure", ["timeout", "redirect", "rejected", "wrong_model", "echo", "address"])
def test_cloud_failures_are_bounded_and_replay_without_errors(client, monkeypatch, failure):
    import asyncio

    from backend.application.matches import table_opponent

    enable_cloud(monkeypatch)
    calls = []

    cancelled = Event()

    async def unavailable(self, request):
        calls.append(request)
        if failure == "timeout":
            try:
                await asyncio.sleep(1.5)
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return completion("vote:3")
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://other.example/"})
        if failure == "wrong_model":
            return httpx.Response(200, json={**completion("vote:3").json(), "model": "other-model"})
        if failure == "address":
            return completion("talk", "我看见了 https://api.siliconflow.cn/v1/chat/completions")
        if failure == "echo":
            return httpx.Response(200, json={"debug": "fixture-credential", **completion("vote:3").json()})
        return httpx.Response(401, json={"error": "PRIVATE_ERROR"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unavailable)
    if failure == "timeout":
        monkeypatch.setattr(table_opponent, "_TURN_SECONDS", 0.5)
    path = create(client)
    for _ in range(3):
        table = advance(client, path)
    assert len(calls) == 1
    if failure == "timeout":
        assert cancelled.is_set()
    assert table["model_opponent"] == {"seat": 2, "decisions": 0, "fallbacks": 1}
    with SessionLocal() as db:
        row = db.get(TableSession, path.rsplit("/", 1)[1])
        for hidden in ("PRIVATE_ERROR", "fixture-credential", "api.siliconflow.cn", "other.example"):
            assert hidden not in str((row.setup, row.projection, row.moves, table))


def test_model_replay_uses_original_provider_after_switching_configuration(client, monkeypatch):
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import Phase

    enable_cloud(monkeypatch)
    calls = []

    async def provider(self, request):
        calls.append(request)
        return completion("vote:3")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider)
    records = []

    def replay_vote():
        table = QuickTable(0, 9, "play", "Seer", [], model_log=records)
        table.state.day = 1
        table.state.phase = Phase.DAY_VOTE
        vote = table._ask(table.state.player("2"), "VOTE")
        assert vote.target_id == "3"
        assert vote.metadata["provider"] == table.opponent.provider
        return table.opponent.provider

    assert replay_vote() == "siliconflow"
    monkeypatch.delenv("AIWEREWOLF_TABLE_MODEL_PROVIDER")
    enable(monkeypatch)
    assert replay_vote() == "siliconflow"
    records[0].pop("provider")
    assert replay_vote() == "loopback"
    assert len(calls) == 1


@pytest.mark.parametrize("count", [9, 12])
def test_model_wolf_can_vote_after_public_speeches_without_losing_private_context(client, monkeypatch, count):
    from backend.application.matches.quick import QuickTable
    from backend.engine.models import EventType
    from backend.engine.models import Phase

    enable_cloud(monkeypatch)
    prompts = []

    async def provider(self, request):
        prompts.append(json.loads(json.loads(request.content)["messages"][-1]["content"].split("\n", 1)[1]))
        return completion("vote:1")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider)
    table = QuickTable(3, count, "play", "Seer", [], model_log=[])
    table.initialize()
    table.state.day = 1
    table.state.phase = Phase.DAY_SPEECH
    for player in table.state.players:
        table._log(EventType.CHAT_MESSAGE, "public", {"actor_id": player.id, "speech": "今天我会先听3号发言。"})
    table.state.phase = Phase.DAY_VOTE
    actor = table.state.player("2")
    assert actor.role.value == "Werewolf"
    action = table._ask(actor, "VOTE")
    assert len(prompts) == 1
    assert action.metadata["provider"] == "siliconflow"
    assert "known_wolf_teammates" in str(prompts[0]["decision_context"]["confirmed_private_facts"])
    assert "seer_result" not in str(prompts)
    legal = {o["target_seat"] for o in prompts[0]["action_options"]}
    mates = {p.seat for p in table.state.players if p.alignment.value == "wolf"} & legal
    assert mates and legal - mates
    assert prompts[0]["pack_vote"]["teammate_seats"] == sorted(mates)
    assert prompts[0]["pack_vote"]["other_options"] == [
        o["option_id"] for o in prompts[0]["action_options"] if o["target_seat"] not in mates
    ]


def test_exercise_forbids_external_model_even_with_inherited_cloud_config(client, monkeypatch):
    enable_cloud(monkeypatch)
    monkeypatch.setenv("AIWEREWOLF_EXERCISE", "1")
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    assert client.get(ROOT + "/capabilities").json() == {"model_opponent": False}
    assert client.post(ROOT, json=SETUP).status_code == 503


def test_unidentified_cloud_reply_cannot_count_as_real_opponent(client, monkeypatch):
    enable_cloud(monkeypatch)

    async def provider(self, request):
        data = completion("vote:3").json()
        del data["model"]
        return httpx.Response(200, json=data)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", provider)
    path = create(client)
    for _ in range(3):
        table = advance(client, path)
    assert table["model_opponent"] == {"seat": 2, "decisions": 0, "fallbacks": 1}
