"""Offline decisions from complete mirrored seeds, kept separate from strategy promotion."""

import pytest

from backend.llm.deepseek import DeepSeekClient
from scripts.experiments import track_c_learned as learned
from tests.test_advice_promotion import _batch
from tests.test_advice_shadow import _fake
from tests.test_advice_shadow import _route
from tests.test_track_c_learned import snapshot


def test_vote_contexts_follow_real_prompt_delivery_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(DeepSeekClient, "complete", _fake)
    args = _route(tmp_path, shadow_decisions=3)
    report = learned.run(args, *snapshot())
    rows = [row for g in report["games"] for row in g["advice_shadow"]["vote_contexts"]]
    assert (
        sum(r["stable"] for r in report["advice_shadow"]["vote_contexts"])
        == report["advice_shadow"]["totals"]["stable"]
    )
    assert sum(r["opportunities"] for r in rows) == report["advice_shadow"]["totals"]["opportunities"]
    assert sum(r["stable"] for r in rows) == report["advice_shadow"]["totals"]["stable"] > 0
    assert all(r["target_gain"] == r["target_loss"] == r["target_same"] == 0 for r in rows)
    assert ("Seer", "own_check") in {(r["role"], r["scene"]) for r in rows}
    assert ("Werewolf", "pack") in {(r["role"], r["scene"]) for r in rows}
    assert report["vote_screen"]["paused"] == []
    assert learned.run(args, *snapshot()) == report


def trial():
    header, games = _batch(1301, pairs=3)
    for game in games:
        shadow = game["advice_shadow"]
        role = next(iter(shadow["by_role"]))
        scene = "pack" if role == "Werewolf" else "own_check"
        shadow["vote_contexts"] = [
            dict(
                role=role,
                scene=scene,
                **shadow["totals"],
                target_gain=0,
                target_loss=0,
                target_same=1,
                favored_advice=3,
                favored_control=0,
                stable_favored_advice=1,
                stable_favored_control=0,
                unverified=0,
            )
        ]
        for row in [shadow["vote_contexts"][0], shadow["vote_futures"]]:
            row.update(reaction_sensitive=0, reaction_tested=0)
        if role == "Werewolf":
            for row in [shadow["vote_contexts"][0], shadow["vote_futures"]]:
                row.update(favored_advice=0, favored_control=3, stable_favored_advice=0, stable_favored_control=1)
    return header, games


def test_one_seed_with_three_control_wins_does_not_pause_and_exclusion_is_pairwise():
    from backend.eval.advice_context import vote_screen

    header, games = trial()
    result = vote_screen((header, games))
    assert result["paused"] == [{"role": "Werewolf", "scene": "pack"}]
    assert result["verified_pairs"] == 3
    assert next(r for r in result["contexts"] if r["role"] == "Werewolf")["future"]["negative_seeds"] == 3
    for game in games:
        if game["camp"] == "village" and game["seed"] != 1301:
            game["fallback_count"] = 1
    result = vote_screen((header, games))
    assert result["verified_pairs"] == 1 and not result["paused"]
    assert next(r for r in result["contexts"] if r["role"] == "Werewolf")["future"]["negative_seeds"] == 1


@pytest.mark.parametrize("field", ["stable_changed", "target_gain", "favored_control", "scene", "role"])
def test_screen_refuses_missing_or_inconsistent_context_evidence(field):
    from backend.eval.advice_context import vote_screen

    batch = trial()
    row = batch[1][0]["advice_shadow"]["vote_contexts"][0]
    row[field] = "unknown" if field in {"scene", "role"} else 2
    with pytest.raises(ValueError):
        vote_screen(batch)
    del batch[1][0]["advice_shadow"]["vote_contexts"]
    with pytest.raises(ValueError):
        vote_screen(batch)


def test_contrary_target_evidence_keeps_a_context_under_observation():
    from backend.eval.advice_context import vote_screen

    batch = trial()
    case = next(game for game in batch[1] if game["camp"] == "village")
    case["advice_shadow"]["vote_contexts"][0].update(target_same=0, target_loss=1)
    result = vote_screen(batch)
    seer = next(r for r in result["contexts"] if r["role"] == "Seer")
    assert seer["decision"] == "observe" and seer["target"]["negative_seeds"] == 1


def test_screening_removes_only_matching_votes_before_calling_the_model_and_locks_provenance(tmp_path, monkeypatch):
    import json

    from backend.eval.advice_promotion import held_out_fingerprint
    from scripts.experiments.track_c_duel import _digest
    from tests.test_advice_promotion import _write

    calls = []

    def complete(client, messages, **kwargs):
        payload = json.loads(messages[1]["content"].partition("\n")[2])
        context = payload["decision_context"]
        if context["situation"]["phase"] == "DAY_VOTE":
            calls.append(
                (
                    context["identity"]["role"],
                    bool(context["external_knowledge"]),
                    context["situation"]["vote_rules"]["is_pk_vote"],
                )
            )
        return _fake(client, messages, **kwargs)

    monkeypatch.setattr(DeepSeekClient, "complete", complete)
    tips = snapshot()[0]
    initial, games = trial()
    stats = initial["sources"]
    stats["tips"] = len(tips)
    stats["held_out_fingerprint"] = held_out_fingerprint(
        stats["source_fingerprint"], "advice-v2-" + _digest(tips), 9, [901]
    )
    stats["held_out_lineups"] = 1

    def opts(folder, **kw):
        return _route(tmp_path / folder, players=9, context_tokens=12000, shadow_decisions=2, **kw)

    baseline = learned.run(opts("baseline"), tips, stats)
    assert any(role == "Werewolf" and included for role, included, _ in calls)

    def runoff_opportunities(report):
        return sum(
            row["opportunities"]
            for row in report["advice_shadow"]["vote_contexts"]
            if row["scene"] == "runoff" and row["role"] == "Werewolf"
        )

    initial["conditions"] = dict(baseline["conditions"], seed=1301, pairs=3)
    initial["candidate"] = baseline["candidate"]
    initial["lessons"] = len(tips)
    initial["sources"] = dict(
        stats,
        held_out_lineups=3,
        held_out_fingerprint=held_out_fingerprint(
            stats["source_fingerprint"], initial["candidate"], 9, range(1301, 1304)
        ),
    )
    source = tmp_path / "frozen"
    _write(source, (initial, games))
    calls.clear()
    screened = learned.run(opts("next", screen_from=source), tips, stats)
    assert screened["screening"]["paused"] == [{"role": "Werewolf", "scene": "pack"}]
    assert screened["candidate"] != initial["candidate"]
    assert screened["advice_shadow"]["excluded"]["screened"] > 0
    assert any(role == "Seer" and included for role, included, _ in calls)
    wolf_votes = [(included, runoff) for role, included, runoff in calls if role == "Werewolf"]
    assert any(not runoff for _, runoff in wolf_votes)
    assert not any(included and not runoff for included, runoff in wolf_votes)
    # This fake client ignores tips, so the same runoff opportunities survive in both arms.
    # Count opportunities, not extra replays that can take free slots after screening.
    assert runoff_opportunities(screened) == runoff_opportunities(baseline)
    if runoff_opportunities(baseline):
        assert any(included and runoff for included, runoff in wolf_votes)
    assert screened["totals"]["baseline_tips"] == 0
    calls.clear()
    assert screened == learned.run(opts("next", screen_from=source), tips, stats)
    with pytest.raises(ValueError, match="duplicate"):
        learned.run(opts("duplicate", screen_from=source, seed=1301), tips, stats)
    changed = opts("other", screen_from=source)
    changed.model_revision = "other"
    with pytest.raises(ValueError, match="incompatible"):
        learned.run(changed, tips, stats)
    assert not calls


def test_a_different_opponent_response_prevents_premature_pausing():
    from backend.eval.advice_context import vote_screen

    batch = trial()
    game = next(g for g in batch[1] if g["camp"] == "wolf")
    for row in [game["advice_shadow"]["vote_futures"], game["advice_shadow"]["vote_contexts"][0]]:
        row.update(reaction_tested=1, reaction_sensitive=1)
    assert not vote_screen(batch)["paused"]


@pytest.mark.parametrize(
    "text,scene",
    [
        ("", "first_open"),
        ("我是预言家，5号金水。", "gold"),
        ("我是预言家，5号查杀。", "red"),
        ("我是预言家，1号查杀。", "disputed"),
    ],
)
def test_context_only_uses_delivered_case_and_never_truth_or_claim_text(text, scene):
    from backend.domains.werewolf.planner import LLMActionPlanner
    from backend.eval.advice_shadow import vote_scene
    from tests.test_vote_preview import CTX
    from tests.test_vote_preview import prepared
    from tests.test_vote_preview import say
    from tests.test_vote_preview import table

    game, players = table(9)
    game.state.day = 1
    if text:
        say(game, players[4], text)
    req = prepared(game, players[1])
    ctx = LLMActionPlanner._prompt_payload(req, CTX)["decision_context"]
    assert vote_scene(req, ctx) == scene
    ctx["current_task"]["decision_frame"].pop("village", None)
    assert vote_scene(req, ctx) == "first_open"


def test_offline_screen_reconstructs_trial_only_and_does_not_change_verdict(tmp_path, capsys):
    import json

    from scripts.experiments.track_c_review import main
    from scripts.experiments.track_c_review import review
    from tests.test_advice_promotion import _write

    source = tmp_path / "source"
    _write(source, trial())
    original = review(source)
    main(["--trial", str(source), "--vote-screen"])
    result = json.loads(capsys.readouterr().out)
    screen = result.pop("vote_screen")
    assert result == original
    assert screen["paused"] == [{"role": "Werewolf", "scene": "pack"}]
    assert screen["verified_pairs"] == 3
    old = tmp_path / "legacy"
    _write(old, _batch(1301, pairs=3))
    assert "vote_screen" not in review(old)
    with pytest.raises(ValueError, match="Missing vote contexts"):
        review(old, screen=True)
