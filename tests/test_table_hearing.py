from types import SimpleNamespace

import pytest

from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable

START = [{"option": "stay"}, {"option": "vote:3"}, {"option": "talk", "speech": "我怀疑3号。"}]


def play(*options, version=6):
    moves = [*START, *({"option": option} for option in options)]
    return QuickTable(1, 9, "play", "Villager", moves, bot_version=version).play_turn()


def exile_vote(table, seat):
    return next(e for e in table["events"] if e["kind"] == "vote" and e["text"] == "放逐" and e["actor"] == seat)


def test_public_citation_can_move_one_ballot_without_revealing_ballot_early():
    paused = play()
    prompt = paused["prompt"]
    assert prompt["kind"] == "HEARING"
    question = paused["events"][-1]
    assert question["hearing"] == "question"
    assert (question["actor"], question["addressed"]) == (3, 1)
    [evidence] = [option for option in prompt["options"] if option["type"] == "cite"]
    assert evidence["evidence"] == {"seq": 23, "subject": 4}
    assert not paused["events"][22]["private"]
    assert "归票4号" in paused["events"][22]["text"]
    assert not [e for e in paused["events"] if e["kind"] == "vote" and e["text"] == "放逐"]

    cited = play(evidence["id"])
    assert cited["prompt"]["kind"] == "VOTE"
    assert cited["events"][: len(paused["events"])] == paused["events"]
    assert not [e for e in cited["events"] if e["kind"] == "vote" and e["text"] == "放逐"]
    assert next(e for e in cited["events"] if e.get("hearing") == "cite")["reference"] == 23
    assert exile_vote(play(evidence["id"], "vote:4"), 3)["target"] == 4
    assert exile_vote(play("pass", "vote:4"), 3)["target"] == 1


def test_old_save_and_unknown_reference():
    assert play(version=5)["prompt"]["kind"] == "VOTE"
    with pytest.raises(IllegalMove):
        play("cite:2")


def test_only_current_public_positions_from_eligible_other_speakers_count():
    from backend.domains.werewolf.table_hearing import hearing_plan

    def line(seq, actor, subject, **overrides):
        return {
            "seq": seq,
            "actor": actor,
            "day": 2,
            "kind": "speech",
            "phase": "DAY_SPEECH",
            "private": False,
            "text": f"我怀疑{subject}号。",
            **overrides,
        }

    events = [
        line(1, 3, 1),
        line(2, 6, 4),
        line(3, 8, 4),
        line(4, 7, 2),
        line(5, 1, 6),  # The human cannot supply their own evidence.
        line(6, 9, 6),  # No longer eligible to vote.
        line(7, 5, 6, private=True),
        line(8, 2, 6, day=1),
        line(9, 2, 6, phase="DAY_PK_SPEECH"),
        line(10, 2, 6, addressed=6),
        line(11, 4, 9),  # The proposed target has already died.
    ]
    live = set(range(1, 9))
    assert hearing_plan(events, 2, 1, live, live) == (
        3,
        [{"seq": 4, "subject": 2, "support": 1}, {"seq": 3, "subject": 4, "support": 2}],
    )
    assert hearing_plan(events, 2, 1, live - {3}, live) is None
    assert hearing_plan(events, 2, 1, live - {1}, live - {1}) is None
    assert hearing_plan([*events, line(12, 3, 2)], 2, 1, live, live) is None


def test_evidence_cannot_override_private_facts_or_a_different_vote():
    from backend.agent_harness.contracts import ActionOption

    game = QuickTable(1, 9, "play", "Villager", [])
    game.citation = (3, 4, 2)
    voter = game.state.player("3")
    original, suggested, other = (ActionOption(f"vote:{n}", "vote", {"target_id": n}) for n in ("1", "4", "5"))
    options = [original, suggested, other]
    clear = SimpleNamespace(known_wolves=[], private_events=[])
    assert game._consider_citation(clear, voter, original, options) is suggested
    assert game._consider_citation(clear, voter, other, options) is other
    assert game._consider_citation(clear, voter, original, [original, other]) is original
    pack = SimpleNamespace(known_wolves=[{"id": "4"}], private_events=[])
    assert game._consider_citation(pack, voter, original, options) is original
    for target, is_wolf in (("1", True), ("4", False)):
        check = {"payload": {"kind": "seer_result", "target_id": target, "is_wolf": is_wolf}}
        informed = SimpleNamespace(known_wolves=[], private_events=[check])
        assert game._consider_citation(informed, voter, original, options) is original


def test_late_seer_claim_answers_from_the_actual_campaign_record():
    from backend.domains.werewolf.table_roleplay import Temperament

    def speech(text, phase="DAY_SPEECH", actor="6"):
        return {"type": "CHAT_MESSAGE", "day": 1, "phase": phase, "payload": {"actor_id": actor, "speech": text}}

    claim = "我跳预言家，查杀8号。今天我投8号。"
    question = "6号，你竞选时只说听8号发言，现在为什么突然说昨晚验了8号？"
    debate = SimpleNamespace(accusers={"8": {"6"}}, refuted={}, stated={})
    for on_badge, expected in (
        ("警徽给我，我先听8号。", "我警上没报8号的查验"),
        (claim, "我在警上就报过8号"),
    ):
        history = [speech(on_badge, "DAY_BADGE_SPEECH"), speech(claim), speech(question, actor="1")]
        voice = Temperament(6, history, 1)
        seat, response = voice.retort("8", ["1", "8"], debate, {}, {}, {"8"}, {"6"}, ["6"], None, version=6)
        assert seat == "8"
        assert expected in response
    _, old = voice.retort("8", ["1", "8"], debate, {}, {}, {"8"}, {"6"}, ["6"], None)
    assert "给8号报查杀的是6号" in old
