"""Challenge quotations retain the source's speaker and meaning."""

import pytest

from tests.test_public_discussion import request
from tests.test_public_discussion import talk
from tests.test_reply_grounding import play


@pytest.mark.parametrize(
    "source, utterance, needs_repair",
    [
        ("我没说过“3号是狼”。", "2号，你说“3号是狼”，依据呢？", True),
        ("我信4号。", "2号，你说“我信4号”。2号，你还提到“3号是狼”，依据呢？", True),
        ("我信4号。", "2号，你说“我信4号”。2号，你提到“3号是狼”，依据呢？", True),
        ("我信4号。", "3号转述了“2号，你说3号是狼”，其实是误会。", False),
        ("我信4号。", "3号当时这么问的。“2号，你说3号是狼”，其实是误会。", False),
        ("我信4号。", "二号，你说“3号是狼”，有什么证据？", True),
        ("我信4号。", "我先说说我的意见。2号，你说“3号是狼”，有什么证据？", True),
        ("我不觉得3号是狼。", "2号，你说“3号是狼”，有什么证据？", True),
        ("我没说过3号是狼。", "2号，你说“3号是狼”，有什么证据？", True),
        ("我信4号。", "2号，你说“3号是狼”，有什么证据？", True),
        ("我信4号。", "2号，你说“我信4号”，有什么证据？", False),
        ("我不觉得3号是狼。", "2号，你说“我不觉得3号是狼”，有什么证据？", False),
        ("我没说过3号是狼。", "2号，你说“我没说过3号是狼”，有什么证据？", False),
        ("我信4号。", "2号，如果你说3号是狼，你会给出什么证据？", False),
        ("我不觉得3号是狼，但4号是狼。", "2号，你说“4号是狼”，有什么证据？", False),
        ("我没说过3号是狼。现在我认为3号是狼。", "2号，你说“3号是狼”，有什么证据？", False),
    ],
)
def test_challenge_attribution(source, utterance, needs_repair):
    req = request(talk(1, "id2", source, day=2))
    chosen, calls = play(req, utterance, "2号，你最怀疑谁？")
    assert len(calls) == 1 + needs_repair
    assert bool(chosen.metadata["speech_unsupported_quote"]) == needs_repair


@pytest.mark.parametrize(
    "discussion, utterance, needs_repair",
    [
        (None, "二号，你说我像狼？", True),
        (None, "二号，你觉得谁像狼？", False),
        (
            {
                "speeches": [
                    {"speaker": "2号", "text": "我信4号。"},
                    {"speaker": "2号", "text": "我也信5号。"},
                ]
            },
            "2号，你刚才说“我信4号”，依据呢？",
            False,
        ),
        ({"speeches": [{"speaker": "2号", "text": "我不认为十一号是狼。"}]}, "二号，你说“一号是狼”，依据呢？", True),
        ({"speeches": [{"speaker": "2号", "text": "我不认为十一号是狼。"}]}, "二号，你说“十一号是狼”，依据呢？", True),
    ],
)
def test_retained_discussion_scope(discussion, utterance, needs_repair):
    from backend.domains.werewolf.discussion import CHALLENGE_SKILL
    from backend.domains.werewolf.discussion import unsupported_challenge_quote

    prompt = {
        "capabilities": {"loaded_skills": [{"name": CHALLENGE_SKILL}]},
        "decision_context": {
            "situation": {"decision_kind": "werewolf.talk"},
            "current_task": {"discussion": discussion},
        },
    }
    assert unsupported_challenge_quote(prompt, utterance) is needs_repair
