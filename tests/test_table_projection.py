from copy import deepcopy

from backend.application.matches.timeline import model_table


def test_model_board_maps_actor_ids_and_preserves_cursor_and_vote_weights():
    players = [
        {"id": f"P{i}-x", "seat": i, "name": f"村民{i}", "role": "Villager", "persona": {"age": 24}} for i in [2, 1]
    ]
    snapshot = {
        "id": "mid",
        "seq": 17,
        "players": players,
        "events": [
            {"type": "GAME_START", "day": 0, "phase": "SETUP", "payload": {}},
            {"type": "PHASE_CHANGED", "day": 1, "phase": "NIGHT_START", "payload": {}},
            {
                "type": "PRIVATE_INFO",
                "day": 1,
                "phase": "NIGHT_SEER_ACTION",
                "visibility": "private",
                "visible_to": ["P1-x"],
                "payload": {"kind": "seer_result", "target_id": "P2-x", "is_wolf": False},
            },
            {
                "type": "VOTE_CAST",
                "day": 1,
                "phase": "DAY_VOTE",
                "payload": {"voter_id": "P2-x", "target_id": "P1-x", "vote_weight": 1.5, "is_pk_vote": True},
            },
            {"type": "GAME_END", "day": 1, "phase": "DAY_RESOLVE", "payload": {"reason": "all_wolves_dead"}},
        ],
        "winner": "village",
    }
    saved = deepcopy(snapshot)
    board = model_table(snapshot)
    assert snapshot == saved
    assert board["seq"] == board["revision"] == 17
    assert board["event_count"] == 5
    assert [p["seat"] for p in board["players"]] == [1, 2]
    assert board["players"][0] == {"name": "村民1", "seat": 1, "known": True, "role": "Villager"}
    assert [e["seq"] for e in board["events"]] == [1, 2, 3, 4]
    assert [e["kind"] for e in board["events"]] == ["night", "check", "vote", "end"]
    check, vote = board["events"][1:3]
    assert (check["actor"], check["target"], check["private"]) == (1, 2, True)
    assert (vote["actor"], vote["target"], vote["weight"], vote["text"]) == (2, 1, 1.5, "加赛")


def test_public_projection_does_not_infer_missing_roles():
    board = model_table({"id": "mid", "players": [{"id": "P1", "seat": 1, "name": "席一"}], "events": []})
    assert not board["players"][0]["known"]
    assert "role" not in board["players"][0]
