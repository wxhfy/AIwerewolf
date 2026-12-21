"""A policy override may change one vote without changing the team's target."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.engine.game import WerewolfGame
from scripts.experiments import track_c_duel as duel


def run(monkeypatch, seed=101, players=7):
    games = []
    original = WerewolfGame.play

    def capture(self):
        games.append(self)
        return original(self)

    monkeypatch.setattr(WerewolfGame, "play", capture)
    _, report = duel._match(SimpleNamespace(players=players, local_port=None), seed, "wolf")
    return games[0], report


def test_executed_vote_is_not_necessarily_a_changed_team_target(monkeypatch):
    _, report = run(monkeypatch)
    assert report["adopted"] == 1 and report["pack_target_changes"] == 0
    (effect,) = report["pack_effects"]
    assert effect["target"] == effect["without_overrides"] == "5"
    assert effect["proposals"] == {"6": {"2": "5"}}
    assert effect["votes"] == {"2": "5", "6": "5"}
    assert effect["originals"] == {"6": "7"}
    assert report["changes"][0]["event_seq"] < effect["tally_seq"]
    assert "reasoning" not in json.dumps(report)


def test_multiwolf_day_compares_the_joint_tally_once(monkeypatch):
    _, report = run(monkeypatch, players=12)
    effects = report["pack_effects"]
    assert len(effects) == len({e["day"] for e in effects})
    assert any(len(e["originals"]) > 1 for e in effects)
    assert sum(len(e["originals"]) for e in effects) == report["adopted"]
    assert report["pack_target_changes"] == sum(e["target"] != e["without_overrides"] for e in effects)


@pytest.mark.parametrize(
    "damage", ["missing_proposal", "bad_tally", "late_proposal", "wrong_actor", "future_choice", "fake_original"]
)
def test_inconsistent_visible_or_committed_votes_block_attribution(monkeypatch, damage):
    game, report = run(monkeypatch)
    row = next(r for r in game.state.decision_records if r.metadata["duel"]["intervened"])
    proposal = next(e for e in row.observation["private_events"] if e["payload"].get("kind") == "wolf_attack_vote")
    if damage == "missing_proposal":
        row.observation["private_events"].remove(proposal)
    elif damage == "late_proposal":
        proposal["seq"] = report["changes"][0]["event_seq"] + 1
    elif damage == "wrong_actor":
        proposal["payload"]["actor_id"] = row.player_id
    elif damage == "fake_original":
        report["changes"][0]["original"] = "attack:4"
    elif damage == "future_choice":
        report["changes"][0]["event_seq"] += 1
    else:
        tally = next(e for e in game.state.events if e.payload.get("kind") == "wolf_attack_tally")
        tally.payload["target_id"] = "7"
    with pytest.raises(ValueError):
        duel._pack_effects(game, report["changes"])


def test_the_team_result_can_change_with_full_evidence(monkeypatch):
    _, report = run(monkeypatch, seed=117)
    (effect,) = report["pack_effects"]
    assert report["pack_target_changes"] == report["pack_override_nights"] == 1
    assert (effect["without_overrides"], effect["target"]) == ("4", "5")
    assert effect["vote_seqs"]["2"] < effect["vote_seqs"]["7"] < effect["tally_seq"]
    assert report["pack_adopted"] == 1


def test_no_trigger_and_non_wolf_policy_are_not_pack_exposures():
    args = SimpleNamespace(players=8, local_port=None)
    for arm in ("baseline", "village"):
        _, report = duel._match(args, 101, arm)
        assert report["pack_adopted"] == report["pack_target_changes"] == 0
        assert not report["pack_effects"]
