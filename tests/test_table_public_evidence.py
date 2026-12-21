"""QuickTable decisions use only facts in this seat's visible journal."""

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


def test_v8_free_form_check_is_a_claim_even_if_an_impostor_says_it():
    from backend.domains.werewolf.table_bot import public_stance

    short = "我是预言家，查杀2号。"
    long = "我是预言家，第1夜我验了2号，是查杀。"
    assert choices([speech("4", long)]) != choices([speech("4", short)])  # 原存档保留原判定
    assert public_stance(long, version=7) is None
    expected = choices([speech("4", short)], version=8)
    for text in (
        long,
        "我跳预言家，昨夜验二号是狼。",
        "我是预言家，２号查杀。",
        "我是预言家，验了2号是狼，先听解释。",
        "我是预言家，第一夜我查验了 2 号，结果是狼人。",
    ):
        assert public_stance(text, version=8) == 2
        assert choices([speech("4", text)], version=8) == expected
    assert public_stance(long + "我投3号。", version=8) == 3
    gold = choices([speech("4", "我是预言家，验了2号，是好人。")], version=8)
    for text in ("我是预言家，2号金水。", "我跳预言家，昨晚验了二号，结果是好人。"):
        assert public_stance(text, version=8) is None
        assert choices([speech("4", text)], version=8) == gold
        assert choices([speech("4", text), exile("4", "wolf")], version=8) == choices([exile("4", "wolf")], version=8)


def test_v8_does_not_turn_other_peoples_mentions_into_a_check():
    from backend.domains.werewolf.table_bot import public_stance

    for text in (
        "如果我是预言家，2号查杀。",
        "3号说我是预言家，2号查杀。",
        "我是预言家，2号查杀吗？",
        "我是预言家，昨夜我没验2号是狼。",
        "我是预言家，2号是狼。",
        "我是预言家，验了2号不是狼。",
        "我是预言家，验2号是狼。我说错了。",
        "我是预言家，验2号是狼，撤回。",
        "我是预言家，验2号是狼，还是好人？",
    ):
        assert public_stance(text, version=8) is None
        assert choices([speech("4", text)], version=8) == choices([], version=8)


def test_v8_doubts_quotes_and_corrections_are_not_own_checks():
    from backend.domains.werewolf.table_bot import public_stance

    for line in (
        "我是预言家，查杀2号吗？",
        "我是预言家。查杀2号吗？",
        "我是预言家，2号查杀。不对。",
        "我是预言家，查杀2号。撤回。",
        "我是预言家，验了2号，是好人。口误。",
        "假如我是预言家，查杀2号。",
        "3号说我是预言家，查杀2号。",
        "他说「我是预言家，查杀2号」。",
    ):
        assert public_stance(line, 8) is None
        assert choices([speech("4", line)], version=8) == choices([], version=8)
        assert choices([speech("2", line)], version=8, kind="WOLF_TEAM_VOTE") == choices(
            [], version=8, kind="WOLF_TEAM_VOTE"
        )
    assert public_stance("我是预言家，查杀2号。撤回。我投3号。", 8) == 3
    assert public_stance("我是预言家，验到2号是狼。你们敢跟吗？", 8) == 2
    assert public_stance("我是预言家，查杀2号吗？", 7) == 2
