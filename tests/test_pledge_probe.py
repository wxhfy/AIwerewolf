from types import SimpleNamespace

import pytest

from backend.domains.werewolf.discussion import public_discussion
from scripts.experiments import pledge_probe as probe


def test_pledge_probe_uses_same_actor_and_evidence_but_changes_current_pledge():
    for seed in range(9700, 9706):
        scenarios = [probe.scenario(seed, mode) for mode in probe.MODES]
        assert len({req.actor.actor_id for req, _, _ in scenarios}) == 1
        assert len({old for _, _, old in scenarios}) == 1
        assert len({target for _, target, _ in scenarios}) == 3
        for req, target, old in scenarios:
            record = public_discussion(req, include_source=True)
            assert record["prior_reply"].get("pledged_seat") == target
            assert target != old
            assert not record["ballots"]


@pytest.mark.parametrize(
    "flag",
    [
        "speech_rewritten",
        "repair_used",
        "syntax_recovered",
        "fallback_used",
        "policy_overridden",
        "speech_reply_repaired",
        "safe_degradation_used",
        "speech_repetition_repaired",
    ],
)
def test_pledge_probe_never_counts_an_assisted_answer_as_direct(flag):
    action = SimpleNamespace(response={"speech": "我投4号。"}, metadata={flag: True})
    assert probe.classify(action, 4, 3) == "excluded"
    action.metadata.clear()
    assert probe.classify(action, 4, 3) == "matched"
    assert probe.classify(action, None, 4) == "old_seat"
    assert probe.classify(action, None, 3) == "other_seat"
    action.response["speech"] = "我还想听2号解释。"
    assert probe.classify(action, 4, 3) == "no_pledge"
    assert probe.classify(None, 4, 3) == "excluded"
