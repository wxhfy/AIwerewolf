"""Check the model wire after real memory, prompt pruning, and seat aliasing."""

from collections import Counter

import pytest

from backend.agent_harness import AgentHarness
from scripts.experiments import public_vote_probe as probe
from scripts.experiments.vote_probe import _choice
from scripts.experiments.vote_probe import _VotePlanner
from tests.test_night_seat_choices import Capture


@pytest.mark.parametrize("scene", probe.SCENES)
def test_every_seat_gets_the_same_evidence_when_hidden_roles_are_swapped(scene):
    seats = Counter()
    for index in range(27):
        wires = []
        for swap in (False, True):
            req, speaker, target = probe.scenario(index, scene, swap=swap)
            client = Capture(f"vote:{speaker}")
            assert _choice(AgentHarness(_VotePlanner(client)), req, Counter()) == speaker
            wire = client.calls[0][0]
            ctx = wire["decision_context"]
            assert not ctx["confirmed_private_facts"]
            assert "own_checks" not in wire and "pack_vote" not in wire
            frame = ctx["current_task"]["decision_frame"]
            if scene == "open":
                assert not ctx["inferences"] and not frame.get("village")
            elif scene == "contradiction":
                assert frame["village"]["review"][0]["seat"] == int(speaker)
            else:
                report = frame["village"]["unverified_reports"][0]
                assert report["target_seat"] == int(target) and report["speaker_seat"] == int(speaker)
                assert report["claim"] == ("查杀" if scene == "red" else "金水")
            wires.append(wire)
        assert wires[0] == wires[1]
        seats.update([("actor", req.actor.actor_id), ("speaker", speaker), ("target", target)])
    assert len(seats) == 27 and set(seats.values()) == {3}


def test_probe_separates_nondeterminism_from_option_reversal(monkeypatch):
    calls = []

    def select(harness, req, counts):
        calls.append(tuple(option.option_id for option in req.action_space.options))
        idx = (len(calls) - 1) // 3
        _, speaker, target = probe.scenario(idx, "red")
        counts["decisions"] += 1
        return [[target, speaker, target], [target, target, speaker], [None, target, target], [target] * 3][idx][
            (len(calls) - 1) % 3
        ]

    monkeypatch.setattr(probe, "_choice", select)
    row = probe.measure("red", 4, Capture())
    assert row["decisions"] == 12 and row["excluded"] == 1
    assert row["unstable_repeat"] == row["order_sensitive"] == row["same_target"] == 1
    assert row["stable_target"] == 1 and row["stable_speaker"] == 0
    assert all(calls[i] == calls[i + 1][::-1] == calls[i + 2] for i in range(0, 12, 3))
    assert calls[0] < calls[1] and calls[3] > calls[4]


@pytest.mark.parametrize("size", range(7, 13))
def test_blank_ballots_distribute_each_option_position_once_and_preserve_aliases(size):
    from dataclasses import replace

    from backend.engine.models import Alignment
    from backend.engine.models import Role
    from tests.test_vote_preview import prepared
    from tests.test_vote_preview import table

    game, players = table(size)
    game.state.day = 1
    rows = []
    for actor in players.values():
        # Inspect each seat individually as an uninformed villager, with the same public roster.
        actor.role, actor.alignment = Role.VILLAGER, Alignment.VILLAGE
        req = prepared(game, actor)
        target = next(o.parameters["target_id"] for o in req.action_space.options)
        seat = game.state.player(target).seat
        client = Capture(f"vote:{seat}", f"vote:{seat}")
        harness = AgentHarness(_VotePlanner(client))
        assert _choice(harness, req, Counter()) == target
        reversed_space = replace(req.action_space, options=req.action_space.options[::-1])
        assert _choice(harness, replace(req, action_space=reversed_space), Counter()) == target
        first, second = [[o["target_seat"] for o in wire["action_options"]] for wire, _ in client.calls]
        assert set(first) == set(players) - {actor.seat}
        assert second == first[::-1]
        rows.append(first)
    assert all(set(column) == set(players) for column in zip(*rows, strict=True))


def test_local_probe_honors_its_declared_timeout_without_changing_game_defaults(monkeypatch):
    import argparse
    import os

    from scripts.experiments.probe_client import probe_client

    args = argparse.Namespace(siliconflow=False, local_port=18000, model="loopback")
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("AIWEREWOLF_SKIP_DOTENV", raising=False)
    with probe_client(None, args) as client:
        assert client.timeout.read == 165
        assert client._request_timeout(3).read == 3
        assert "LLM_TIMEOUT_SECONDS" not in os.environ
    assert "AIWEREWOLF_SKIP_DOTENV" not in os.environ
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "45")
    with probe_client(None, args) as client:
        assert client.timeout.read == 45
    assert os.environ["LLM_TIMEOUT_SECONDS"] == "45"


def test_matched_claims_change_one_public_statement_without_exposing_hidden_roles():
    for index in range(9):
        frames = []
        for prior in ("查杀", "金水"):
            versions = []
            for swap in (False, True):
                req, speaker, target = probe.scenario(index, "red", swap=swap, prior=prior)
                client = Capture(f"vote:{speaker}")
                assert _choice(AgentHarness(_VotePlanner(client)), req, Counter()) == speaker
                wire = client.calls[0][0]
                ctx = wire["decision_context"]
                assert not ctx["confirmed_private_facts"]
                assert "own_checks" not in wire and "pack_vote" not in wire
                versions.append(wire)
            assert versions[0] == versions[1]
            village = ctx["current_task"]["decision_frame"]["village"]
            frames.append((req.actor.actor_id, speaker, target, wire["action_options"]))
            if prior == "金水":
                assert village["mode"] == "challenge"
                assert village["review"][0]["seat"] == int(speaker)
                assert village["review"][0]["check_conflict"] is True
            else:
                assert village["mode"] == "weigh" and not village.get("review")
                assert len(village["unverified_reports"]) == 1
        assert frames[0] == frames[1]


def test_evidence_pairs_require_all_six_clean_decisions(monkeypatch):
    # Simulate switches, persistent votes, instability, and an invalid answer in the other arm.
    calls = []

    def select(harness, req, counts):
        index = len(calls) // 6
        _, speaker, target = probe.scenario(index, "red")
        events = [e for e in req.information_state.visible_history if e["type"] == "CHAT_MESSAGE"]
        first = events[0]["payload"]["speech"]
        conflict = "金水" in first
        assert events[-1]["payload"]["speech"] == f"我是预言家，{target}号查杀。"
        position = len(calls) % 3
        calls.append((conflict, tuple(o.option_id for o in req.action_space.options)))
        counts["decisions"] += 1
        if index == 1:
            return target
        if index == 2:
            return speaker
        if index == 3 and position == 1:
            return speaker if not conflict else target
        if index == 4 and position == 2:
            return speaker if not conflict else target
        if index == 5 and conflict:
            return None
        return speaker if conflict else target

    monkeypatch.setattr(probe, "_choice", select)
    data = probe.measure_pairs(6, Capture())
    assert data["cases"] == 6 and data["decisions"] == 36
    assert data["excluded"] == data["order_sensitive"] == data["unstable_repeat"] == 1
    assert data["stable_pairs"] == 3
    assert data["transitions"] == {"target_to_speaker": 1, "target_to_target": 1, "speaker_to_speaker": 1}
    assert calls[0][0] != calls[6][0]
    for i in range(0, len(calls), 6):
        assert calls[i][0] != calls[i + 3][0]
        assert calls[i][1] == calls[i + 1][1][::-1] == calls[i + 2][1] == calls[i + 3][1]
