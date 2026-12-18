"""Matched all-camp comparisons run without contacting a model or the application database."""

import json
import subprocess
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest

from scripts.experiments import track_b_model_pair as bench


def options(folder, **overrides):
    return SimpleNamespace(
        **{
            "output": folder,
            "seed": 901,
            "pairs": 1,
            "players": 7,
            "context_tokens": 6000,
            "local_port": None,
            "model": None,
            "model_revision": None,
        }
        | overrides
    )


@pytest.fixture
def pair(tmp_path):
    a = bench.play(options(tmp_path / "a"))
    return a, deepcopy(a)


def test_simulation_mirrors_two_camps_and_resumes_without_private_data(tmp_path, monkeypatch):
    opts = options(tmp_path / "a")
    a = bench.play(opts)
    wolf, village = a["games"]
    assert {wolf["camp"], village["camp"]} == {"village", "wolf"}
    assert wolf["lineup"] == village["lineup"]
    assert len(wolf["seats"]) + len(village["seats"]) == 7
    assert all(game["model_decisions"] == 0 for game in a["games"])
    assert not any(k in json.dumps(a) for k in ("observation", "raw_output", "reasoning", "persona", "api_key"))
    monkeypatch.setattr(bench, "_game", lambda *_: pytest.fail("attempted to replay a finished game"))
    assert bench.play(opts) == a == bench.read_run(opts.output)
    with pytest.raises(ValueError, match="different"):
        bench.play(options(opts.output, context_tokens=7000))
    path = opts.output / "901-wolf.json"
    path.write_text(path.read_text().replace('"seed": 901', '"seed": 902'))
    with pytest.raises(ValueError, match="checksum"):
        bench.read_run(opts.output)


def test_comparison_counts_independent_seeds_and_missing_opportunities(pair):
    a, b = pair
    for run in pair:
        for game in run["games"]:
            for seat in game["seats"]:
                if seat["role"] == "Werewolf":
                    seat.update(actions=2, speech=0.0, final=50.0)
    wolves = [s for game in b["games"] for s in game["seats"] if s["role"] == "Werewolf"]
    wolves[0].update(speech=None, final=80.0)
    wolves[1].update(speech=20.0, final=40.0)
    report = bench.compare(a, b)
    assert report["status"] == "simulation"
    assert report["eligible_seeds"] == [901] and not report["excluded"]
    role = report["roles"]["Werewolf"]
    assert role["final"] == {"seeds": 1, "pairs": 2, "a": 50.0, "b": 60.0, "delta": 10.0, "ci95": [-100, 100]}
    assert role["speech"]["a"] == 0 and role["speech"]["b"] == 20 and role["speech"]["pairs"] == 1
    assert report["camps"]["wolf"]["wins"]["pairs"] == 1
    assert report["balanced_win_rate"]["pairs"] == 2
    assert report["balanced_win_rate"]["seeds"] == 1


@pytest.mark.parametrize("failure", ["fallback", "missing", "invalid", "unverified", "incomplete", "no_actions"])
def test_incomplete_or_unsafe_arm_excludes_whole_seed(pair, failure):
    a, b = pair
    if failure == "missing":
        b["games"].pop()
    else:
        b["games"][0]["issues"].append(failure)
    report = bench.compare(a, b)
    assert report["eligible_seeds"] == []
    assert failure in report["excluded"][0]["reasons"]
    assert report["balanced_win_rate"]["a"] is None and report["balanced_win_rate"]["ci95"] is None


@pytest.mark.parametrize("key", ["context_tokens", "players", "fingerprint", "simulated"])
def test_different_conditions_never_generate_a_ranking(pair, key):
    a, b = pair
    b["conditions"][key] = "different"
    with pytest.raises(ValueError, match="conditions"):
        bench.compare(a, b)


@pytest.mark.parametrize("key", ["lineup", "score_version", "duplicate"])
def test_incompatible_games_fail_closed(pair, key):
    a, b = pair
    if key == "duplicate":
        b["games"].append(b["games"][0])
    else:
        b["games"][0][key] = "different"
    with pytest.raises(ValueError):
        bench.compare(a, b)


def test_local_arms_reject_same_artifact_even_under_different_names(pair):
    a, b = pair
    for run, alias in zip(pair, ("first", "second"), strict=True):
        run["conditions"]["simulated"] = False
        run["model"] = {"name": alias, "revision": "same"}
    with pytest.raises(ValueError, match="revision"):
        bench.compare(a, b)


def test_each_camp_uses_its_own_planner_and_local_routing(monkeypatch, tmp_path):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient

    def complete(client, messages, **kwargs):
        assert (
            client.base_url in {"http://127.0.0.1:8123/v1", "http://127.0.0.1:8124/v1"} and client.model == "test-model"
        )
        return FakeLLMClient().complete(messages, **kwargs)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    opts = options(tmp_path / "a", local_port=8123, model="test-model", model_revision="fixture1")
    a = bench.play(opts)
    for game in a["games"]:
        assert game["model_decisions"] == sum(s["actions"] for s in game["seats"]) > 0
        assert game["opponent_decisions"] > 0 and not game["issues"]
    b = bench.play(options(tmp_path / "b", local_port=8124, model="test-model", model_revision="fixture2"))
    assert bench.compare(a, b)["status"] == "small_sample"


def test_cli_produces_an_offline_report(tmp_path):
    cmd = [sys.executable, "-m", "scripts.experiments.track_b_model_pair"]
    for arm in ("a", "b"):
        subprocess.run([*cmd, "play", "--output", str(tmp_path / arm), "--pairs", "1"], check=True, capture_output=True)
    output = subprocess.check_output([*cmd, "compare", "--a", str(tmp_path / "a"), "--b", str(tmp_path / "b")])
    report = json.loads(output)
    assert report["status"] == "simulation" and len(report["eligible_seeds"]) == 1


def test_means_weight_seeds_not_number_of_surviving_seats():
    result = bench._paired([(1, 0, 100), (2, 50, 0), (2, 50, 0), (1, 100, None)])
    assert result["seeds"] == 2 and result["pairs"] == 3
    assert result["a"] == 25 and result["b"] == 50 and result["delta"] == 25


def test_diagnostics_keep_denominators_for_excluded_games(pair):
    a, b = pair
    a["games"][0]["issues"].append("fallback")
    d = bench.compare(a, b)["diagnostics"]["a"]
    assert d["subject_decisions"] == sum(s["actions"] for g in a["games"] for s in g["seats"])
    assert d["speech_turns"] >= d["speech_rewrites"]


def test_cli_rejects_partial_model_arguments(tmp_path):
    with pytest.raises(SystemExit) as err:
        bench.main(["play", "--output", str(tmp_path), "--local-port", "9000", "--model", "local"])
    assert err.value.code == 2 and not list(tmp_path.iterdir())


def test_free_provider_opt_in_uses_only_fixed_route_and_environment(tmp_path, monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient

    name = "Qwen/Qwen2.5-7B-Instruct"
    monkeypatch.setenv("SILICONFLOW_API_KEY", "test-credential-value")
    monkeypatch.setenv("SILICONFLOW_BASE_URL", "https://example.invalid")
    seen = []

    def complete(client, messages, **kwargs):
        assert client.provider == "siliconflow" and client.model == name
        assert client.base_url == "https://api.siliconflow.cn/v1"
        seen.append(True)
        return {**FakeLLMClient().complete(messages, **kwargs), "model": name}

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    args = options(tmp_path, siliconflow=True, model=name, model_revision="alias-20261218")
    report = bench.play(args)
    assert seen and not report["conditions"]["simulated"]
    assert report["conditions"]["provider"] == "siliconflow"
    assert all(g["model_decisions"] > 0 and not g["issues"] for g in report["games"])
    assert all("test-credential-value" not in p.read_text() for p in tmp_path.iterdir())


def test_cloud_requires_explicit_model_and_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    args = options(tmp_path, siliconflow=True, model="Qwen/Qwen2.5-7B-Instruct", model_revision="alias")
    with pytest.raises(ValueError, match="SILICONFLOW_API_KEY"):
        bench.play(args)
    monkeypatch.setenv("SILICONFLOW_API_KEY", "testing")
    args.model = "Pro/unknown"
    with pytest.raises(ValueError, match="model"):
        bench.play(args)
    assert not list(tmp_path.iterdir())


def test_cloud_receipts_separate_retries_repairs_and_model_identity(tmp_path, monkeypatch):
    from backend.llm.deepseek import DeepSeekClient
    from backend.llm.fake import FakeLLMClient

    name = "Qwen/Qwen2.5-7B-Instruct"
    monkeypatch.setenv("SILICONFLOW_API_KEY", "test-credential-value")

    def complete(client, messages, **kwargs):
        return {
            **FakeLLMClient().complete(messages, **kwargs),
            "model": name,
            "usage": {"total_tokens": 6},
            "_retry_count": 1,
        }

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    report = bench.play(options(tmp_path, siliconflow=True, model=name, model_revision="alias"))
    for g in report["games"]:
        audit = g["cloud_calls"]
        assert audit["completed"] == audit["requests"] >= g["subject_decisions"] > 0
        assert audit["reported_retries"] == audit["completed"]
        assert audit["tokens"] == 6 * audit["completed"]
        assert audit["unconfirmed"] == 0
        assert audit["errors"] == {}


def test_mismatched_receipt_and_failed_call_cannot_disclose_provider_payload():
    import httpx

    class Provider:
        model = "example"
        provider = "siliconflow"

        def complete(self, messages, **params):
            if len(messages) == 1:
                raise httpx.ReadTimeout("sensitive detail")
            return {"model": "private-other", "choices": [{"finish_reason": "length"}]}

    observed = bench.CloudCalls(Provider())
    with pytest.raises(httpx.ReadTimeout):
        observed.complete([{}])
    with pytest.raises(RuntimeError, match="unconfirmed"):
        observed.complete([])
    assert observed.report()["errors"] == {"timeout": 1}
    assert observed.report()["unconfirmed"] == 1
    assert "sensitive" not in json.dumps(observed.report()) and "private" not in json.dumps(observed.report())


def test_glm_standard_alias_is_supported_but_pro_variant_is_not(tmp_path, monkeypatch):
    monkeypatch.setenv("SILICONFLOW_API_KEY", "test-credential-value")
    name = "THUDM/GLM-4-9B-0414"
    args = options(tmp_path, siliconflow=True, model=name, model_revision="alias")
    assert bench.model_config(args)["model"] == name
    args.model = "Pro/" + name
    with pytest.raises(ValueError, match="model"):
        bench.model_config(args)
