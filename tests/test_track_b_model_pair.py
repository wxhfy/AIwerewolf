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
    assert a["conditions"]["decision_policy"] == "table-bot"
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


@pytest.mark.parametrize("key", ["context_tokens", "players", "fingerprint", "simulated", "decision_policy"])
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
    assert a["conditions"]["decision_policy"] == "autonomous-v1"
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
        assert not {"stage", "request", "request_id"} & kwargs.keys()
        body = FakeLLMClient().complete(messages, **kwargs)
        body["choices"][0]["finish_reason"] = "length"
        return {
            **body,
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
        assert audit["missing_receipts"] == 0
        assert audit["truncated"] == sum(s["truncated"] for s in audit["by_stage"]) == audit["completed"]
        assert 0 < audit["affected_decisions"] <= g["subject_decisions"]
        assert all(s["phase"] and s["kind"].startswith("werewolf.") for s in audit["by_stage"])
        assert "benchmark-" not in json.dumps(audit)
    stages = {s["stage"] for g in report["games"] for s in g["cloud_calls"]["by_stage"]}
    assert "initial" in stages and "deliberation" not in stages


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


def vote_state(ballots, exile=None, *, runoff=(), sheriff=None):
    from backend.engine.models import Alignment
    from backend.engine.models import EventType
    from backend.engine.models import GameEvent
    from backend.engine.models import Phase
    from backend.engine.models import Player
    from backend.engine.models import Role

    players = [
        Player(
            str(i),
            i,
            str(i),
            Role.WEREWOLF if i <= 2 else Role.VILLAGER,
            Alignment.WOLF if i <= 2 else Alignment.VILLAGE,
        )
        for i in range(1, len(ballots) + 1)
    ]
    events = []

    def add(kind, **payload):
        seq = len(events) + 1
        events.append(GameEvent(str(seq), 0, 1, Phase.DAY_VOTE, kind, "public", payload, seq=seq))

    for pk, votes in [(False, enumerate(ballots, 1)), (True, runoff)]:
        for voter, target in votes:
            add(
                EventType.VOTE_CAST,
                voter_id=str(voter),
                target_id=str(target),
                is_pk_vote=pk,
                vote_weight=1.5 if voter == sheriff else 1.0,
            )
    if exile:
        add(EventType.PLAYER_DIED, player_id=str(exile), reason="vote")
    return SimpleNamespace(players=players, events=events)


def test_village_split_only_counts_real_wolf_targets_and_replays_weighted_votes():
    # 1 and 2 are wolves. Sheriff 3 backs 1. Switching 4 from 2 to 1 beats 5 by half a vote.
    state = vote_state([5, 5, 1, 2, 4], 5, sheriff=3)
    report = bench.village_votes(state)
    assert report["unverified_days"] == []
    (row,) = report["rounds"]
    assert row["wolf_targets"] == [1, 2]
    assert row["hits"] == 2 and row["ballots"] == 3
    assert row["exile"] == 5 and not row["wolf_exiled"]
    assert row["flips"] == [
        {"voter": 3, "from": 1, "to": 2},
        {"voter": 4, "from": 2, "to": 1},
        {"voter": 5, "from": 4, "to": 1},
    ]
    # Without the badge every such edit only forces a runoff.
    assert not bench.village_votes(vote_state([5, 5, 1, 2, 4], 5))["rounds"][0]["flips"]


def test_village_runoff_uses_only_decisive_ballots_and_legal_targets():
    # First round 3:3. Only seats outside the tie can vote in the runoff.
    state = vote_state([3, 3, 1, 1, 1, 3], runoff=[(2, 3), (4, 3), (5, 1), (6, 1)])
    (row,) = bench.village_votes(state)["rounds"]
    assert row["pk"] and row["ballots"] == 3 and row["hits"] == 2
    assert row["exile"] is None and row["flips"] == [{"voter": 4, "from": 3, "to": 1}]
    state.events.pop()
    assert bench.village_votes(state) == {"rounds": [], "unverified_days": [1]}


def test_village_vote_report_rejects_unreproducible_outcomes():
    assert bench.village_votes(vote_state([3, 3, 1, 1, 1], 3))["unverified_days"] == [1]
    assert bench.village_votes(vote_state([3, 3, 1, 1]))["unverified_days"] == [1]
    (row,) = bench.village_votes(vote_state([3, 3, 1, 1, 1], 1))["rounds"]
    assert row["wolf_exiled"] and row["flips"] == []


def test_pair_summary_excludes_failed_seeds_and_distinguishes_legacy_missing_votes(pair):
    a, b = pair
    village = a["games"][1]
    assert "village_votes" in village and "village_votes" not in a["games"][0]
    village["village_votes"] = bench.village_votes(vote_state([5, 5, 1, 2, 4], 5, sheriff=3))
    del b["games"][1]["village_votes"]
    summary = bench.compare(a, b)["village_votes"]
    assert summary["a"]["games"] == 1 and summary["b"]["missing_seeds"] == [901]
    assert summary["a"]["split_wolf_rounds"] == 1 and summary["a"]["one_vote_rounds"] == 1
    assert summary["a"]["consolidation_rounds"] == 1
    assert village["village_votes"]["rounds"][0]["tally"] == [
        {"seat": 1, "weight": 1.5},
        {"seat": 2, "weight": 1},
        {"seat": 4, "weight": 1},
        {"seat": 5, "weight": 2},
    ]
    assert summary["a"]["hits"] == 2 and summary["a"]["ballots"] == 3
    b["games"][0]["issues"].append("fallback")
    assert bench.compare(a, b)["village_votes"]["a"]["games"] == 0


def test_village_runoff_without_a_wolf_on_the_ballot_is_not_a_miss(pair):
    state = vote_state([3, 3, 4, 3, 4, 4], runoff=[(1, 3), (2, 3), (5, 4), (6, 3)], exile=3)
    a, b = pair
    a["games"][1]["village_votes"] = bench.village_votes(state)
    summary = bench.compare(a, b)["village_votes"]["a"]
    assert summary["no_hit_rounds"] == 0 and summary["no_wolf_candidate_rounds"] == 1
    assert summary["one_vote_rounds"] == 0 and summary["ballots"] == 2


def test_changing_to_a_wolf_without_other_village_support_is_not_consolidation(pair):
    a, b = pair
    state = vote_state([2, 3, 1, 3, 4], 3, sheriff=3)
    a["games"][1]["village_votes"] = bench.village_votes(state)
    summary = bench.compare(a, b)["village_votes"]["a"]
    assert summary["one_vote_rounds"] == 1
    assert summary["consolidation_rounds"] == summary["split_wolf_rounds"] == 0


def test_truncation_outcomes_join_distinct_decisions_without_repair_masking_missing_receipts():
    class Client:
        model = "test"

        def complete(self, messages, **params):
            return {"model": self.model, "choices": [{"finish_reason": "length"}]}

    observed = bench.CloudCalls(Client())
    for stage in ("deliberation", "initial", "repair"):
        observed.complete([])
        observed.record_completion("secret-1", "NIGHT_WITCH_ACTION", "werewolf.witch", stage, True)
    # One decision can create both save and poison records. Another has no model receipt.
    row = SimpleNamespace(
        metadata={"harness_request_id": "secret-1", "repair_used": True}, is_valid=True, fallback_used=False
    )
    missing = SimpleNamespace(metadata={"harness_request_id": "secret-2"}, is_valid=True, fallback_used=False)
    calls = bench.cloud_game_report([observed], [row, row, missing])
    assert calls["completed"] == calls["truncated"] == 3
    assert calls["affected_decisions"] == 1 and calls["missing_receipts"] == 1
    assert calls["decision_requests"] == 2 and bench.cloud_unverified(calls, 3)
    assert {s["stage"] for s in calls["by_stage"]} == {"deliberation", "initial", "repair"}
    assert all(s["repair_used"] == 1 for s in calls["by_stage"])
    assert "secret-" not in json.dumps(calls)
    legacy = observed.report()
    assert bench.cloud_totals([legacy]) == legacy
    mixed = bench.cloud_totals([legacy, calls])
    assert mixed["completed"] == 6 and mixed["unattributed_completed"] == 3
    assert mixed["by_stage"] == calls["by_stage"]


@pytest.mark.parametrize(("repair_option", "resolution"), [("vote:2", "repair_used"), ("vote:4", "fallback")])
def test_truncated_vote_reaches_real_repair_before_resolution_is_counted(repair_option, resolution):
    from backend.domains.werewolf.planner import LLMActionPlanner
    from tests.test_public_discussion import CTX
    from tests.test_vote_seat_choices import vote

    class Client:
        model = "fixture"
        calls = 0

        def complete(self, messages, **params):
            self.calls += 1
            text = '{"option_id":' if self.calls == 1 else json.dumps({"option_id": repair_option, "response": {}})
            reason = "length" if self.calls == 1 else "stop"
            return {"model": self.model, "choices": [{"message": {"content": text}, "finish_reason": reason}]}

    request = vote()
    planner = LLMActionPlanner(Client())
    runtime = SimpleNamespace(harnesses={"seat": SimpleNamespace(planner=planner)})
    observers = bench.observe_cloud(runtime, {"provider": "siliconflow"}, ["seat"])
    action = planner.next_step(request, CTX).action_selection
    row = SimpleNamespace(
        metadata={**action.metadata, "harness_request_id": request.request_id},
        fallback_used=action.metadata["fallback_used"],
        is_valid=True,
    )
    calls = bench.cloud_game_report(observers, [row])
    assert calls["requests"] == calls["completed"] == 2
    assert calls["decision_requests"] == calls["affected_decisions"] == 1
    assert not bench.cloud_unverified(calls, 1)
    stages = {s["stage"]: s for s in calls["by_stage"]}
    assert stages["initial"]["truncated"] == stages["initial"][resolution] == 1
    assert stages["repair"]["completed"] == 1 and stages["repair"]["truncated"] == 0


def test_vote_preview_delivery_counts_distinguish_clipped_and_missing_receipts():
    def row(status, **flags):
        return SimpleNamespace(
            phase="DAY_VOTE",
            request="VOTE",
            fallback_used=False,
            is_valid=True,
            metadata={"context_budget": {"vote_preview": status}, **flags},
        )

    rows = [row("included"), row("included", policy_overridden=True), row("pruned"), row("unavailable"), row(None)]
    rows.append(SimpleNamespace(phase="DAY_BADGE_ELECTION", request="BADGE_ELECTION"))
    assert bench.vote_preview_counts(rows) == {
        "votes": 5,
        "included": 2,
        "pruned": 1,
        "unavailable": 1,
        "unrecorded": 1,
        "included_unassisted": 1,
    }


def test_model_token_budget_is_shared_by_seats_and_shadow_replays(monkeypatch):
    elapsed = [0.0]
    monkeypatch.setattr(bench, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(bench, "sleep", lambda delay: elapsed.__setitem__(0, elapsed[0] + delay))
    calls = []

    class Client:
        model = "test"

        def complete(self, messages, **params):
            calls.append((elapsed[0], params["request_timeout_seconds"]))
            # Response latency already pays part of the token budget.
            elapsed[0] += 1
            return {"model": self.model, "usage": {"total_tokens": 3000}, "choices": []}

    pacer = bench.CloudPacer(45000)
    seat, replay = [bench.CloudCalls(Client(), pacer) for _ in range(2)]
    for observer in seat, replay, seat:
        observer.complete([], request_timeout_seconds=30)
    assert calls == [(0, 30), (4, 27), (8, 27)]
    assert seat.report()["tokens"] == 6000
    assert replay.report()["tokens"] == 3000
    with pytest.raises(TimeoutError):
        replay.complete([], request_timeout_seconds=2)
    assert len(calls) == 3


def test_cloud_pacer_has_no_effect_on_non_cloud_trials(tmp_path):
    with pytest.raises(ValueError, match="cloud-tpm"):
        bench.play(options(tmp_path, cloud_tpm=45000))
    assert not list(tmp_path.iterdir())


def test_exits_use_only_confirmed_deaths_after_the_game_no_guesses_from_decisions():
    from backend.engine.models import Alignment
    from backend.engine.models import EventType
    from tests.test_vote_preview import table

    game, players = table(9)
    wolves = [p for p in players.values() if p.alignment == Alignment.WOLF]
    villagers = [p for p in players.values() if p.alignment == Alignment.VILLAGE]
    game.state.day = 1
    game._kill(villagers[0].id, "wolf")
    game._kill(villagers[0].id, "poison")
    game._kill(wolves[0].id, "poison")
    game._kill(villagers[1].id, "hunter")
    game._log(EventType.HUNTER_SHOT, "public", {"target_id": wolves[1].id})
    game._kill(villagers[2].id, "vote")
    assert bench.exit_counts(game.state) is None
    game.state.day = 2
    game._kill(villagers[3].id, "milk_through")
    game.state.winner = Alignment.WOLF
    report = bench.exit_counts(game.state)
    assert report == {
        "attack_village": 1,
        "poison_wolf": 1,
        "hunter_village": 1,
        "vote_village": 1,
        "milk_through_village": 1,
        "first_night_village": 1,
        "first_night_wolf": 1,
    }
    assert not any(p.name in str(report) or p.id in str(report) for p in players.values())
    game.state.events.pop()
    assert bench.exit_counts(game.state) is None
