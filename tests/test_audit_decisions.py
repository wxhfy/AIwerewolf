"""Exercise the read-only replay audit without a provider or a running backend."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role

ROOT = Path(__file__).resolve().parents[1]
SECRET = "仅限本人可见的隐私字段"


@pytest.fixture
def history(tmp_path):
    path = tmp_path / "test 空格?#.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE games (id TEXT, status TEXT);
            CREATE TABLE game_snapshots (game_id TEXT, seq INTEGER, truth_state TEXT);
            CREATE TABLE agent_decisions (
                game_id TEXT, id TEXT, day INTEGER, phase TEXT, player_id TEXT, observation TEXT,
                parsed_action TEXT, is_valid INTEGER, created_at INTEGER
            );
            CREATE TABLE published_reviews (game_id TEXT, status TEXT, publish_allowed INTEGER);
            CREATE TABLE track_c_post_game_jobs (game_id TEXT, status TEXT, metadata TEXT,
                                                  lessons_stored INTEGER, promoted_count INTEGER);
        """)
        for mid in ("first", "second"):
            state = GameState(
                id=mid,
                day=1,
                phase=Phase.GAME_END,
                players=[
                    Player("a", 1, SECRET, Role.SEER, Alignment.VILLAGE),
                    Player("b", 2, "匿名", Role.WEREWOLF, Alignment.WOLF),
                ],
            )
            actions = [
                (Phase.NIGHT_SEER_ACTION, EventType.NIGHT_ACTION, {"action_type": "divine", "target_id": "b"}),
                (
                    Phase.DAY_SPEECH,
                    EventType.CHAT_MESSAGE,
                    {"action_type": "talk", "speech": SECRET, "metadata": {"speech_rewritten": True}},
                ),
                (Phase.DAY_VOTE, EventType.VOTE_CAST, {"action_type": "vote", "target_id": "b", "vote_weight": 8}),
                (Phase.BADGE_TRANSFER, EventType.SYSTEM_MESSAGE, {"action_type": "vote", "target_id": "b"}),
            ]
            for seq, (phase, event_type, action) in enumerate(actions, 1):
                payload = {"actor_id": "a", **action}
                if event_type == EventType.VOTE_CAST:
                    payload = {"voter_id": "a", "target_id": "b", "vote_weight": 1.5}
                state.events.append(
                    GameEvent.create(
                        day=1,
                        seq=seq,
                        phase=phase,
                        type=event_type,
                        visibility="private" if event_type == EventType.NIGHT_ACTION else "public",
                        payload=payload,
                    )
                )
                db.execute(
                    "INSERT INTO agent_decisions VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        f"private-step-{seq}",
                        1,
                        phase.value,
                        "a",
                        json.dumps({"player_id": "a"}),
                        json.dumps(action),
                        1,
                        seq,
                    ),
                )
            db.execute("INSERT INTO games VALUES (?, 'finished')", (mid,))
            db.execute("INSERT INTO game_snapshots VALUES (?, 0, '{}')", (mid,))
            db.execute("INSERT INTO game_snapshots VALUES (?, 4, ?)", (mid, json.dumps(state.moderator_dict())))
            db.execute("INSERT INTO published_reviews VALUES (?, 'approved',1)", (mid,))
            db.execute(
                "INSERT INTO track_c_post_game_jobs VALUES (?, 'completed', ?, 2, 1)",
                (mid, json.dumps({"learning_status": "completed"} if mid == "first" else {})),
            )
    return path


def cli(path, *ids):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/audit_decisions.py"), "--sqlite", str(path), "--match-id", *ids],
        cwd=path.parent,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_read_only_distinguishes_replay_from_stored_results(history):
    before = history.read_bytes()
    result = cli(history, "first", "--match-id", "second", "first")
    assert result.returncode == 0, result.stderr
    assert history.read_bytes() == before
    assert all(
        text not in result.stdout + result.stderr for text in (SECRET, "private-step", "first", "second", str(history))
    )
    payload = json.loads(result.stdout)
    assert payload["matches"] == 2
    replay = payload["rule_replay"]
    assert replay["decisions"] == replay["report_agreement"] == 8
    assert replay["weighted_ballots"] == replay["weighted_matches"] == 2
    assert replay["badge_transfers"] == 2
    for kind in ("ballots", "speeches", "skills"):
        assert replay["coverage"][kind] == {"decisions": 2, "matched": 2, "rate": 1.0}
    pre = payload["before_review"]
    assert pre["interventions"] == pre["interventions_excluded"] == 2
    assert pre["eligible_steps"] == 4
    persisted = payload["recorded_jobs"]
    assert persisted["approved_learning"] == 1
    assert persisted["unknown_learning"] == 1
    assert persisted["lessons_stored"] == 4 and persisted["promoted"] == 2
    assert persisted["subsequent_uses"] is None


@pytest.mark.parametrize("damage", ["missing_event", "wrong_weight", "wrong_target"])
def test_audit_detects_missing_or_inconsistent_evidence(history, damage):
    with closing(sqlite3.connect(history)) as db, db:
        snap = json.loads(
            db.execute("SELECT truth_state FROM game_snapshots WHERE game_id='first' AND seq=4").fetchone()[0]
        )
        if damage == "missing_event":
            del snap["events"][2]
        elif damage == "wrong_weight":
            snap["events"][2]["payload"]["vote_weight"] = 3
        else:
            snap["events"][2]["payload"]["target_id"] = "a"
        db.execute("UPDATE game_snapshots SET truth_state=? WHERE game_id='first' AND seq=4", (json.dumps(snap),))
    result = cli(history, "first")
    assert result.returncode == 1
    assert json.loads(result.stdout)["rule_replay"]["coverage"]["ballots"]["matched"] == 0


def test_no_file_creation_or_payloads_on_input_errors(history):
    missing = history.with_name("absent.sqlite")
    assert cli(missing, "first").returncode == 2 and not missing.exists()
    with closing(sqlite3.connect(history)) as db, db:
        db.execute(
            "UPDATE game_snapshots SET truth_state=? WHERE seq=4",
            (json.dumps({"players": [{"id": "z", "role": SECRET}]}),),
        )
    for mid in ("first", SECRET):
        result = cli(history, mid)
        assert result.returncode == 2
        assert not result.stdout and SECRET not in result.stderr and "Traceback" not in result.stderr


def test_stable_empty_coverage_and_no_job_mistaken_for_applied_learning(history):
    with closing(sqlite3.connect(history)) as db, db:
        db.execute("DELETE FROM agent_decisions WHERE phase='NIGHT_SEER_ACTION'")
        db.execute("DELETE FROM track_c_post_game_jobs WHERE game_id='first'")
        db.execute("UPDATE track_c_post_game_jobs SET status='running'")
        db.execute(
            "UPDATE game_snapshots SET truth_state=json_set(truth_state,'$.events[2].payload.vote_weight',1) WHERE seq=4"
        )
    result = cli(history, "first", "second")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["rule_replay"]["weighted_matches"] == 0
    assert payload["rule_replay"]["coverage"]["skills"] == {"decisions": 0, "matched": 0, "rate": None}
    jobs = payload["recorded_jobs"]
    assert jobs["missing"] == jobs["incomplete"] == 1
    assert jobs["lessons_stored"] == jobs["promoted"] == jobs["approved_learning"] == 0


def test_report_mismatch_sets_nonzero_exit_code(history, monkeypatch, capsys):
    from scripts import audit_decisions as audit

    monkeypatch.setattr(audit, "_compute_per_step_scores", lambda state: [])
    assert audit.main(["--sqlite", str(history), "--match-id", "first"]) == 1
    assert json.loads(capsys.readouterr().out)["rule_replay"]["report_agreement"] == 0


def test_audit_counts_a_complete_segment_group_once_and_verifies_intervention_metadata(history):
    with closing(sqlite3.connect(history)) as db, db:
        snapshot = json.loads(
            db.execute("SELECT truth_state FROM game_snapshots WHERE game_id='first' AND seq=4").fetchone()[0]
        )
        head = snapshot["events"][1]
        head["payload"].update(segment_index=0, segment_total=2, agent_speech_rewritten=True)
        tail = {
            **head,
            "id": "segment-tail",
            "seq": 3,
            "payload": {**head["payload"], "speech": "请解释。", "segment_index": 1},
        }
        snapshot["events"].insert(2, tail)
        for i, event in enumerate(snapshot["events"], 1):
            event["seq"] = i
        db.execute("UPDATE game_snapshots SET truth_state=? WHERE game_id='first' AND seq=4", (json.dumps(snapshot),))
        db.execute(
            "UPDATE agent_decisions SET parsed_action=? WHERE phase='DAY_SPEECH' AND game_id='first'",
            (json.dumps({"action_type": "talk", "speech": SECRET + "\n\n请解释。"}),),
        )
    result = cli(history, "first")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["rule_replay"]["coverage"]["speeches"] == {"decisions": 1, "matched": 1, "rate": 1.0}
    assert payload["before_review"]["interventions_excluded"] == payload["before_review"]["interventions"] == 1


def test_audit_rejects_misattributed_views_even_when_public_speech_matches(history):
    with closing(sqlite3.connect(history)) as db, db:
        db.execute(
            "UPDATE agent_decisions SET observation=? WHERE phase='DAY_SPEECH' AND game_id='first'",
            (json.dumps({"player_id": "b"}),),
        )
    result = cli(history, "first")
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["rule_replay"]["unverified_views"] == 1
    assert payload["rule_replay"]["coverage"]["speeches"]["matched"] == 1


def test_audit_does_not_count_unanchored_questions_as_learning_sources(history):
    from scripts.audit_decisions import audit

    with closing(sqlite3.connect(history)) as db, db:
        text = "2号，你有没有证据？"
        row = db.execute("select truth_state from game_snapshots where game_id='first' and seq=4").fetchone()
        data = json.loads(row[0])
        data["events"][1]["payload"].update(speech=text, metadata={})
        db.execute("update game_snapshots set truth_state=? where game_id='first' and seq=4", (json.dumps(data),))
        view = {"player_id": "a", "players": [{"id": "a", "seat": 1}, {"id": "b", "seat": 2}]}
        db.execute(
            "update agent_decisions set observation=?,parsed_action=? where game_id='first' and phase='DAY_SPEECH'",
            (json.dumps(view), json.dumps({"action_type": "talk", "speech": text})),
        )
    result = audit(history, ["first"])
    assert result["before_review"]["eligible_steps"] == 2
    assert result["before_review"]["audit_only_steps"] == 1
    assert result["replay_passed"]


def test_audit_rejects_a_reply_link_to_a_nonpublic_source(history):
    from scripts.audit_decisions import audit

    with closing(sqlite3.connect(history)) as db, db:
        db.execute("""update game_snapshots set truth_state=json_set(truth_state,'$.events[1].payload.reply_to_seq',1)
            where game_id='first' and seq=4""")
    result = audit(history, ["first"])
    assert not result["replay_passed"]
    assert result["rule_replay"]["additional_replies"] == 1
    assert result["rule_replay"]["verified_reply_links"] == 0
