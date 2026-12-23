"""策略补丁的晋升依据必须来自同一补丁、相同视角的复测。"""

import pytest

from backend.eval.evolution import SimpleEvolutionLoop
from tests.test_track_c_evolution import _approved_report
from tests.test_track_c_evolution import _paired_samples


@pytest.mark.parametrize("omit_patch", [True, False])
def test_delivery_and_a_score_lift_alone_cannot_activate_a_role_patch(omit_patch):
    loop = SimpleEvolutionLoop()
    patch = loop.run_cycle([_approved_report()]).candidate_patches[0]
    left, right = _paired_samples()
    for group, version in ((left, patch.from_version), (right, patch.to_version)):
        for m in group:
            m.metadata.update(
                strategy_version=version,
                target_role=patch.target_role,
                strategy_patch_prompt_count=int(group is right),
                strategy_patch_wrong_role_count=0,
            )
    result = loop.ab_compare(
        left,
        right,
        baseline_version=patch.from_version,
        candidate_version=patch.to_version,
        target_role=patch.target_role,
        patch=None if omit_patch else patch,
    )
    assert not result.accepted
    assert loop.version_manager.active_card(patch.target_role).version == patch.from_version


@pytest.mark.parametrize("limit", [True, -1, 4, "1", None])
def test_bad_shadow_budget_never_starts_a_tournament(monkeypatch, limit):
    from fastapi import HTTPException

    from backend.infrastructure.persistence import evolution
    from backend.interfaces.http.research import run_evolution_cycle

    monkeypatch.setattr(evolution, "run_evolution_cycle", lambda **kwargs: pytest.fail("unexpected work"))
    with pytest.raises(HTTPException) as error:
        run_evolution_cycle({"shadow_decisions": limit})
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "error",
    ["missing", "mismatch", "wrong_game", "inflated", "incomplete", "unstable", "unchanged", "one_seed", "adverse"],
)
def test_patch_attribution_is_paired_deduplicated_and_directional(error):
    from backend.eval.evolution import TournamentRunner
    from tests.test_track_c_evolution import patch_receipt

    patch = SimpleEvolutionLoop().run_cycle([_approved_report()]).candidate_patches[0]
    runner = TournamentRunner()
    left, right = _paired_samples()
    for group in (left, right):
        for m in group:
            m.metadata.update(
                target_role=patch.target_role,
                strategy_patch_prompt_count=int(group is right),
                strategy_patch_wrong_role_count=0,
            )
    for index, m in enumerate(right):
        receipt = patch_receipt(patch.operations, m)
        m.metadata["patch_shadow"] = receipt
        if error == "missing" and not index:
            del m.metadata["patch_shadow"]
        elif error == "mismatch" and not index:
            receipt["digest"] = "another"
        elif error == "wrong_game" and not index:
            receipt["game_id"] = "wrong"
        elif error == "inflated":
            receipt["towards"] = 2
        elif error == "incomplete":
            receipt["verified"] = False
        elif error == "unstable":
            receipt.update(stable_changed=0, stable=0, towards=0, directional=0, control_changed=1)
        elif error == "unchanged" or (error == "one_seed" and index):
            receipt.update(stable_changed=0, towards=0, changed=0)
        elif error == "adverse":
            receipt.update(towards=0, away=1)
    paired = runner.compare_paired_seed_results(left, right, target_role=patch.target_role)
    runner.verify_patch_delivery(paired, left, right, patch.target_role, patch.operations)
    result = runner.acceptance_policy.decide(evolution_comparison=paired)
    assert result.status == ("rolled_back" if error == "adverse" else "needs_more_trials")


def test_role_patch_replays_only_after_commit_and_masks_the_same_bundle(monkeypatch):
    import json

    from backend.application.agents import harness_runtime
    from backend.eval.evolution import PatchOperation
    from backend.eval.evolution import TournamentRunner
    from backend.llm.fake import FakeLLMClient

    observed = []

    class FixtureClient(FakeLLMClient):
        def __init__(self):
            super().__init__("fixture-client")
            self.provider = "fixture"
            self.supports_tool_calling = False

        def complete(self, messages, **params):
            payload = (
                json.loads(messages[1]["content"].partition("\n")[2])
                if messages[1]["content"].startswith("AIWEREWOLF_HARNESS_DECISION")
                else {}
            )
            ctx = payload.get("decision_context", {})
            village = ctx.get("current_task", {}).get("decision_frame", {}).get("village", {})
            if ctx.get("situation", {}).get("phase") == "DAY_SPEECH" and (check := village.get("own_check")):
                informed = bool(ctx["external_knowledge"])
                observed.append(informed)
                line = (
                    f"我是预言家，昨晚验了{check['target_seat']}号，是{check['result']}。"
                    if informed
                    else "我再听听大家的理由。"
                )
                choice = {"option_id": "talk", "response": {"speech": line}}
                return {"choices": [{"message": {"content": json.dumps(choice)}}], "model": self.model}
            return super().complete(messages, **params)

    monkeypatch.setattr(harness_runtime, "create_client", lambda **_: FixtureClient())
    ops = [
        PatchOperation(
            "add", "speech_policy", "一旦查到狼人，应在下一轮白天发言中尽快把查杀转化为公共归票压力。", "测试"
        )
    ]

    def run(limit):
        return TournamentRunner(shadow_decisions=limit)._run_seed(
            8, "seer_v2_candidate", "Seer", strategy_patch_ops=ops
        )

    base = run(0)
    baseline = observed.copy()
    observed.clear()
    candidate = run(2)
    assert observed[: len(baseline)] == baseline
    assert "patch_shadow" not in base.metadata
    receipt = candidate.metadata["patch_shadow"]
    assert receipt["calls"] == len(observed) - len(baseline) == 3
    assert receipt["digest"] == TournamentRunner.patch_digest(ops)
    assert receipt["towards"] == receipt["stable_changed"] == 1
    assert receipt["verified"] and candidate.winner == base.winner
    assert not any(word in str(receipt) for word in ("查杀", "intent", "speech", "player_id"))
