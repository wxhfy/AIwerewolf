"""Private wolf choices should use actor-visible evidence and stay testable under masking."""

from dataclasses import replace

import pytest

from backend.agent_harness import ActionOption
from backend.agent_harness import ActionSpace
from backend.domains.werewolf.communication import audit_public_speech
from backend.domains.werewolf.planner import LLMActionPlanner
from scripts.experiments.pack_ab import PackPlanner
from tests.test_public_discussion import CTX
from tests.test_public_discussion import ballot
from tests.test_public_discussion import request


def night(*history, day=2, legal=(3, 4), role="Werewolf", proposals=(3,)):
    req = request(*history, kind="wolf_team_vote", role=role)
    view = req.information_state.observation
    if len(proposals) > 1:
        view["players"].append({"id": "id5", "name": "时", "alive": True, "seat": 5})
    view.update(
        day=day,
        phase="NIGHT_WOLF_ACTION",
        known_wolves=view["players"][:2] + view["players"][4:],
        pack_proposals=[{"from_seat": i, "target_seat": seat} for i, seat in zip((2, 5), proposals, strict=False)],
    )
    return replace(
        req,
        action_space=ActionSpace(
            tuple(ActionOption(f"attack:id{i}", "attack", {"target_id": f"id{i}"}) for i in legal)
        ),
        domain_metadata={**req.domain_metadata, "day": day},
    )


def frame(payload):
    return payload["decision_context"]["current_task"]["decision_frame"]


@pytest.mark.parametrize("role", ["Werewolf", "WhiteWolfKing"])
def test_proposal_and_public_pressure_are_independent_even_after_pruning(role):
    req = night(
        ballot(1, "id4", "id1", day=1),
        ballot(2, "id4", "id2", day=1, is_pk_vote=True),
        ballot(3, "id3", "id1", phase="DAY_BADGE_ELECTION", day=1),
        ballot(4, "id3", "id2", day=1, visibility="private"),
        ballot(5, "id3", "id2", day=1, vote_weight=0),
        ballot(6, "id3", "id2", day=2),
        ballot(7, "id3", "id2", day=1, badge_election=True),
        ballot(8, "id2", "id1", day=1),
        role=role,
    )
    visible = PackPlanner(None, reveal=True)._prompt_payload(req, CTX, input_token_budget=6000)
    masked = PackPlanner(None, reveal=False)._prompt_payload(req, CTX, input_token_budget=6000)
    expected = [{"seq": 2, "voter_seat": 4, "wolf_seat": 2, "runoff": True}]
    assert frame(visible)["night_evidence"] == expected
    assert frame(visible)["proposals"] == [{"from_seat": 2, "target_seat": 3}]
    assert frame(masked)["night_evidence"] == expected
    frame(visible)["proposals"] = []
    assert visible == masked
    assert "night_evidence" not in frame(
        LLMActionPlanner._prompt_payload(
            replace(req, decision_point=replace(req.decision_point, kind="werewolf.talk")), CTX
        )
    )


def test_newest_public_ballot_can_cancel_earlier_pressure_and_dead_targets_are_not_prioritized():
    req = night(
        ballot(11, "id3", "id4", day=1, is_pk_vote=True),
        ballot(9, "id3", "id1", day=1),
        ballot(10, "id4", "id2", day=1),
        legal=(3,),
    )
    assert not frame(LLMActionPlanner._prompt_payload(req, CTX)).get("night_evidence")


def test_compacted_public_vote_remains_verifiable():
    req = night()
    summary = {"day": 1, "phase": "DAY_VOTE", "votes": [{"seq": 17, "voter_id": "id4", "target_id": "id1"}]}
    info = replace(req.information_state, private_memory=({"public_phase_summaries": [summary]},))
    payload = LLMActionPlanner._prompt_payload(replace(req, information_state=info), CTX)
    assert frame(payload)["night_evidence"] == [{"seq": 17, "voter_seat": 4, "wolf_seat": 1, "runoff": False}]


def test_blind_night_does_not_invent_public_evidence():
    req = night(day=1)
    payload = LLMActionPlanner._prompt_payload(req, CTX)
    assert "首夜" in frame(payload)["objective"]
    assert not frame(payload).get("night_evidence")


@pytest.mark.parametrize("line", ["我昨夜跟了2号的刀。", "我和3号商量好刀4号。", "昨晚我提议刀了5号。"])
def test_first_person_pack_admission_cannot_be_repeated_at_daybreak(line):
    assert "wolf_private_perspective" in audit_public_speech(request(role="Werewolf"), line).violations


@pytest.mark.parametrize("line", ["我怀疑3号跟了2号的刀。", "3号，你是不是昨夜提议刀了5号？", "我和3号商量好投4号。"])
def test_daytime_challenges_and_voting_agreements_are_not_private_admissions(line):
    assert audit_public_speech(request(role="Werewolf"), line).accepted


def test_order_probe_reverses_tool_choices_as_well_as_prompt_options():
    req = night()
    planner = PackPlanner(None, reveal=True, reverse_options=True)
    payload = planner._prompt_payload(req, CTX)
    tool = planner._submit_action_tool(req)["function"]
    assert tool["parameters"]["properties"]["option_id"]["enum"] == [o["option_id"] for o in payload["action_options"]]


def test_factorial_distinguishes_position_bias_adoption_and_dissent():
    from scripts.experiments.pack_ab import compare_factorial

    req = night()
    reqs = [
        replace(
            req,
            request_id=str(i),
            episode_id=f"game-{i // 2}",
            memory_scope=replace(req.memory_scope, episode_id=f"game-{i // 2}"),
        )
        for i in range(4)
    ]
    calls = []

    def choose(req, *, reveal, reverse_options):
        calls.append((reveal, reverse_options))
        if req.request_id == "0":
            return 3 if reveal else 4
        if req.request_id == "1":
            return 4
        if req.request_id == "2":
            return 4 if reverse_options else 3
        return 3

    result = compare_factorial(reqs, choose)
    assert result["games"] == 2
    assert result["valid_sets"] == 4
    assert result["robust_towards"] == 1
    assert result["stable_dissent"] == 1
    assert result["matched_without_proposal"] == 1
    assert result["order_sensitive"] == 1
    assert len(calls) == 16
    for offset in range(4):
        assert len(set(calls[offset::4])) == 4


def test_factorial_rejects_partial_sets_single_choice_and_invalid_proposals():
    from scripts.experiments.pack_ab import compare_factorial

    calls = []

    def choose(req, *, reveal, reverse_options):
        calls.append((reveal, reverse_options))
        return None if reveal and reverse_options else 4

    result = compare_factorial([night(), night(legal=(3,))], choose)
    assert len(calls) == 4
    assert result["valid_sets"] == 0
    assert result["excluded"] == 2
    assert result["single_choice"] == 1
    with pytest.raises(ValueError, match="proposal"):
        compare_factorial([night(proposals=(2,))], choose)


def test_factorial_masks_after_pruning_and_counts_only_a_stable_exact_target():
    from scripts.experiments.pack_ab import compare_factorial

    split = night(proposals=(3, 4))
    observed = []

    def choose(req, *, reveal, reverse_options):
        payload = PackPlanner(None, reveal=reveal, reverse_options=reverse_options)._prompt_payload(
            req, CTX, input_token_budget=6000
        )
        assert bool(frame(payload)["proposals"]) is reveal
        frame(payload)["proposals"] = []
        if reverse_options:
            payload["action_options"].reverse()
        observed.append(payload)
        return 3 if reveal != reverse_options else 4

    result = compare_factorial([split], choose)
    assert len(observed) == 4 and all(w == observed[0] for w in observed)
    assert result["split_proposals"] == 1 and result["robust_towards"] == 0
    assert result["order_sensitive"] == 1


def test_private_disagreement_survives_harness_and_adapter_without_overriding_selected_target():
    import json

    from backend.agent_harness import AgentHarness
    from backend.agent_memory import ActorMemoryService
    from backend.engine.game import WerewolfGame
    from backend.engine.models import Alignment
    from backend.engine.models import EventType
    from backend.engine.models import Phase

    game = WerewolfGame(seed=18, player_count=7)
    game.initialize()
    first, second = [p for p in game.state.players if p.alignment == Alignment.WOLF]
    suggested, challenger = [p for p in game.state.players if p.alignment == Alignment.VILLAGE][:2]
    game.state.day = 1
    game.state.phase = Phase.DAY_VOTE
    game._log(EventType.VOTE_CAST, "public", {"voter_id": challenger.id, "target_id": first.id})
    game.state.day = 2
    game.state.phase = Phase.NIGHT_WOLF_ACTION
    game._log(
        EventType.NIGHT_ACTION,
        "private",
        {"kind": "wolf_attack_vote", "actor_id": first.id, "target_id": suggested.id, "reasoning": "私下推理不外传"},
        visible_to=[first.id, second.id],
    )
    view = game.visibility.for_player(game.state, second.id)
    req = game.decision_adapter.build_request(game.state, second, view, "WOLF_TEAM_VOTE", agent_definition_id="test")
    prepared = ActorMemoryService().prepare(req)
    sent = []

    class Client:
        provider = "fake"
        model = "private-disagreement"
        supports_tool_calling = False

        def complete(self, messages, **kw):
            payload = json.loads(messages[-1]["content"].split("\n", 1)[1])
            sent.append(payload)
            selection = next(o for o in payload["action_options"] if o["target_seat"] == challenger.seat)
            answer = {"option_id": selection["option_id"], "reasoning": "我更担心昨天票过同伴的人。", "response": {}}
            return {"choices": [{"message": {"content": json.dumps(answer)}}]}

    result = AgentHarness(LLMActionPlanner(Client())).run(prepared)
    (decision,) = game.decision_adapter.to_engine_decisions(second, prepared, result)
    assert decision.target_id == challenger.id
    assert not decision.metadata["policy_overridden"] and not decision.metadata["fallback_used"]
    (wire,) = sent
    assert frame(wire)["proposals"] == [{"from_seat": first.seat, "target_seat": suggested.seat}]
    assert frame(wire)["night_evidence"][0]["voter_seat"] == challenger.seat
    assert "私下推理不外传" not in str(wire)


def test_visible_proposals_stabilizing_an_unstable_control_do_not_prove_adoption():
    from scripts.experiments.pack_ab import compare_factorial

    def choose(req, *, reveal, reverse_options):
        return 3 if reveal or reverse_options else 4

    result = compare_factorial([night()], choose)
    assert result["stable_shown_match"] == 1
    assert result["order_sensitive_hidden"] == 1
    assert result["order_sensitive_shown"] == 0
    assert result["order_sensitive"] == 1
    assert result["robust_towards"] == 0


def test_cloud_probe_uses_only_seeded_nights_and_never_reads_user_snapshots(monkeypatch, capsys, tmp_path):
    import json

    from scripts.experiments import pack_ab

    monkeypatch.setenv("SILICONFLOW_API_KEY", "fixture-key")
    model = "Qwen/Qwen2.5-7B-Instruct"
    monkeypatch.setattr(pack_ab, "samples", lambda _: pytest.fail("cloud probe attempted to open a file"))
    for more in ([], ["--synthetic", "2"]):
        with pytest.raises(SystemExit):
            pack_ab.main(["--siliconflow", "--model", model, str(tmp_path / "game.db"), *more])
    with pytest.raises(SystemExit):
        pack_ab.main(["--siliconflow", "--model", "Pro/unknown", "--synthetic", "1"])

    from backend.llm.deepseek import DeepSeekClient

    def choose(client, messages, **kwargs):
        assert client.provider == "siliconflow" and client.base_url == "https://api.siliconflow.cn/v1"
        wire = json.loads(messages[1]["content"].split("\n")[-1])
        action = {"option_id": wire["action_options"][0]["option_id"], "response": {}, "reasoning": "公开压力"}
        return {"model": model, "choices": [{"message": {"content": json.dumps(action)}}]}

    monkeypatch.setattr(DeepSeekClient, "complete", choose)
    pack_ab.main(["--siliconflow", "--model", model, "--synthetic", "4", "--factorial"])
    result = json.loads(capsys.readouterr().out)
    assert result["opportunities"] == result["valid_sets"] == result["order_sensitive_shown"] == 4
    assert result["order_sensitive_hidden"] == 4 and result["robust_towards"] == 0
    assert result["cloud_calls"]["completed"] == 16
    assert "fixture" not in str(result) and result["source"] == "synthetic"


def test_synthetic_night_has_private_proposals_and_independent_public_evidence():
    from scripts.experiments.pack_ab import synthetic_nights

    def cases():
        rows = []
        for req in synthetic_nights(6):
            data = req.information_state.observation
            votes = data["pack_proposals"]
            assert votes and all(v["from_seat"] != data["self_player"]["seat"] for v in votes)
            decision = frame(PackPlanner(None, reveal=True)._prompt_payload(req, CTX))
            rows.append((data["day"], votes, decision.get("night_evidence")))
        return rows

    rows = cases()
    assert rows == cases()
    assert {d for d, _, _ in rows} == {1, 2}
    assert all((d == 2) == bool(evidence) for d, _, evidence in rows)
    assert any(len({v["target_seat"] for v in votes}) > 1 for _, votes, _ in rows)
