"""Outcomes must be attributed to camps independently from the advice condition."""

from scripts.experiments import track_c_learned as experiment
from tests.test_track_b_model_pair import options
from tests.test_track_c_learned import snapshot


def test_mirrored_learning_records_natural_outcome_and_verified_ballots(tmp_path):
    report = experiment.run(options(tmp_path), *snapshot())
    games = report["games"]
    audit = report["balance"]
    assert sum(audit["endings"].values()) == len(games) == 2
    assert audit["village_wins"] == sum(g["winner"] == "village" for g in games)
    assert audit["wolf_wins"] + audit["village_wins"] == 2
    assert audit["same_winner_pairs"] == int(games[0]["winner"] == games[1]["winner"])
    for camp in ("village", "wolf"):
        day = audit["by_advice_camp"][camp]
        assert day["games"] == 1
        assert day["rounds"] > 0 and day["unverified_days"] == 0
        assert 0 <= day["hits"] <= day["ballots"]
        assert day["one_vote_rounds"] <= day["rounds"] - day["wolf_exiles"]
    for g in games:
        assert g["ending"] in {"all_wolves_dead", "all_gods_dead", "all_villagers_dead", "wolves_reached_parity"}
        assert (g["ending"] == "all_wolves_dead") == (g["winner"] == "village")
        assert g["days"] >= 1
    assert experiment.run(options(tmp_path), *snapshot()) == report


def test_public_report_is_linked_to_prior_private_result_and_day_ballots_only():
    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.eval.village_exchange import village_exchange
    from tests.test_village_coordination import private_check
    from tests.test_vote_preview import say
    from tests.test_vote_preview import table

    game, p = table(9)
    say(game, p[4], "我是预言家，查杀5号。")
    say(game, p[5], "我跳预言家，查杀4号。")
    assert village_exchange(game.state)["matched_reports"] == 0
    private_check(game, p[4], p[5])
    say(game, p[4], "我是预言家，查杀5号。")
    say(game, p[4], "我是预言家，查杀5号。")
    game.state.phase = Phase.DAY_VOTE
    for actor in (p[1], p[4], p[5]):
        game._log(EventType.VOTE_CAST, "public", {"voter_id": actor.id, "target_id": p[5].id})
    result = village_exchange(game.state)
    assert result["matched_reports"] == result["other_good_ballots"] == result["matching_ballots"] == 1
    assert result["unmatched_reports"] == result["wolf_reports"] == 1
    assert result["live_red_days"] == result["red_report_days"] == 1
    game.state.day += 1
    game._log(EventType.VOTE_CAST, "public", {"voter_id": p[1].id, "target_id": p[5].id})
    assert village_exchange(game.state) == result


def test_seer_pipeline_exports_only_fixed_counters():
    from types import SimpleNamespace

    from backend.eval.village_exchange import village_exchange
    from tests.test_vote_preview import table

    game, p = table(9)
    trace = {
        "delivery": "offered",
        "initial": "report_intent",
        "final": "direct_report",
        "fallback": False,
        "rewritten": True,
        "truncated": False,
        "raw": "PRIVATE",
    }
    game.state.decision_records = [
        SimpleNamespace(player_id=p[seat].id, metadata={"seer_speech": item}, phase="DAY_SPEECH", request="TALK")
        for seat, item in [(4, trace), (5, trace), (4, dict(trace, initial="PRIVATE")), (4, None)]
    ]
    counts = village_exchange(game.state)
    assert counts["seer_turns"] == 3
    assert counts["delivery_offered"] == counts["initial_report_intent"] == counts["final_direct_report"] == 1
    assert counts["trace_unverified"] == 2
    assert counts["rewritten"] == 1 and counts["fallback"] == 0
    assert "PRIVATE" not in str(counts)


def test_public_vote_receipts_are_verified_against_the_actual_primary_ballot():
    from types import SimpleNamespace

    from backend.engine.models import EventType
    from backend.engine.models import Phase
    from backend.eval.village_exchange import village_exchange
    from tests.test_vote_preview import table

    game, p = table(9)
    game.state.phase = Phase.DAY_VOTE
    for seat in (1, 2, 3, 6, 9, 4, 5):
        game._log(
            EventType.VOTE_CAST, "public", {"voter_id": p[seat].id, "target_id": p[5].id, "is_pk_vote": seat == 9}
        )

    def receipt(seat):
        meta = {"village_vote": {"mode": "weigh", "continued": True, "choice": "accused"}, "repair_used": seat == 2}
        return SimpleNamespace(
            id=str(seat),
            player_id=p[seat].id,
            phase="DAY_VOTE",
            request="VOTE",
            provider="test",
            day=game.state.day,
            fallback_used=False,
            is_valid=True,
            observation={"player_id": p[seat].id},
            metadata=meta,
            parsed_action={"action_type": "vote", "target_id": p[6 if seat == 3 else 5].id},
        )

    rows = [receipt(i) for i in (1, 2, 3, 6, 9, 4, 5)]
    rows[3].metadata["village_vote"]["mode"] = "PRIVATE"
    game.state.decision_records = rows
    counts = village_exchange(game.state)
    assert (
        counts["weigh_ballots"] == counts["weigh_accused"] == counts["weigh_hits"] == counts["continued_ballots"] == 1
    )
    assert counts["excluded_ballots"] == 4
    assert "PRIVATE" not in str(counts)
