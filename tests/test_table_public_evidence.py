"""v7 decisions use only facts in this seat's visible journal."""

from random import Random
from types import SimpleNamespace

from backend.agent_harness.contracts import ActionOption
from backend.domains.werewolf.table_bot import choose_move


def speech(actor, text):
    return {"type": "CHAT_MESSAGE", "day": 1, "phase": "DAY_SPEECH", "payload": {"actor_id": actor, "speech": text}}


def exile(target, camp):
    return {
        "type": "PLAYER_DIED",
        "day": 1,
        "phase": "DAY_VOTE",
        "payload": {"player_id": target, "revealed_camp": camp},
    }


def vote(actor, target, pk=False):
    return {
        "type": "VOTE_CAST",
        "day": 1,
        "phase": "DAY_VOTE",
        "payload": {"voter_id": actor, "target_id": target, "is_pk_vote": pk},
    }


def choices(history, *, version=7, kind="VOTE", count=8):
    players = [{"id": str(i), "seat": i, "alive": i not in {4, 6}} for i in range(1, count + 1)]
    wolf = kind == "WOLF_TEAM_VOTE"
    view = {
        "self_player": {**players[0], "role": "Werewolf" if wolf else "Villager"},
        "players": players,
        "day": 2,
        "known_wolves": players[:1] if wolf else [],
    }
    request = SimpleNamespace(
        domain_metadata={"request_kind": kind, "bot_version": version},
        information_state=SimpleNamespace(observation=view, visible_history=history),
    )
    options = [ActionOption(s, "vote", {"target_id": s}) for s in ("2", "3")]
    return [choose_move(request, options, Random(i))[0].option_id for i in range(32)]


def test_a_public_wolf_flip_withdraws_only_that_authors_clearance():
    report = speech("4", "我是预言家，昨晚验了2号，是好人。")
    flip = exile("4", "wolf")
    assert choices([report, flip], version=6) == ["3"] * 32
    assert choices([report, flip]) == choices([flip])
    assert choices([report, speech("7", "我是预言家，验了2号，是好人。"), flip]) == ["3"] * 32
    assert choices([report, exile("4", "village")]) == ["3"] * 32


def test_do_not_credit_an_ineligible_runoff_voter_for_an_earlier_ballot():
    history = [vote("2", "4"), vote("3", "4", pk=True), exile("4", "wolf")]
    assert choices(history) == choices(history[1:])
    assert choices(history, version=6) != choices(history)


def test_pack_uses_public_guard_rules_and_its_own_previous_night():
    report = speech("2", "我是预言家。")
    night = {
        "type": "PRIVATE_INFO",
        "day": 1,
        "phase": "NIGHT_WOLF_ACTION",
        "payload": {"kind": "wolf_attack_tally", "target_id": "2"},
    }
    # Guard cannot protect the same seat twice. A miss is suggestive, never proof.
    assert set(choices([report], kind="WOLF_TEAM_VOTE")) == {"3"}
    assert set(choices([night, report], kind="WOLF_TEAM_VOTE")) == {"2"}
    assert "2" in choices([report], kind="WOLF_TEAM_VOTE", count=9)
