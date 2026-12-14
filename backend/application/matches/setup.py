"""Create one durable roster and starting projection per room."""

from time import time

from backend.application.matches.executor import prepare_game
from backend.application.matches.spec import MatchExecutionSpec
from backend.core.errors import ServiceError
from backend.db.database import SessionLocal
from backend.db.models import GameRoom
from backend.db.models import GameSnapshot
from backend.db.models import MatchCheckpoint
from backend.db.models import MatchJob
from backend.db.transactions import write_transaction
from backend.infrastructure.persistence.match_state import persist_game_start


def prepare_room(room_id: str, *, moderator: bool) -> dict:
    with write_transaction(SessionLocal) as db:
        room = db.query(GameRoom).filter(GameRoom.id == room_id).with_for_update().first()
        if room is None:
            raise KeyError(room_id)
        if room.current_game_id:
            latest = (
                db.query(GameSnapshot).filter_by(game_id=room.current_game_id).order_by(GameSnapshot.seq.desc()).first()
            )
            if not latest:
                raise ServiceError(409, "match_incomplete", "当前牌局缺少已确认的快照")
            return latest.truth_state if moderator else latest.public_state

        game = prepare_game(seed=room.seed, player_count=room.player_count, rule_pack_id=room.rule_pack_id)
        spec = MatchExecutionSpec.from_game(
            game,
            room_id=room.id,
            seed=room.seed,
            agent_type=room.agent_type,
            rule_pack_id=room.rule_pack_id,
            llm_config=room.llm_config,
        )
        state = game.state
        truth = state.snapshot(show_private=True)
        public = state.snapshot(show_private=False)
        record = persist_game_start(db, state)
        record.status = "prepared"
        db.add(
            GameSnapshot(
                game_id=state.id,
                seq=int(truth.get("seq") or 0),
                day=state.day,
                phase=state.phase.value,
                truth_state=truth,
                public_state=public,
            )
        )
        job = MatchJob(game_id=state.id, room_id=room_id, payload=spec.to_dict(), status="prepared", checkpoint_seq=0)
        db.add(job)
        db.flush()
        # A crash between claiming the job and emitting its first event must also be recoverable.
        db.add(
            MatchCheckpoint(
                game_id=state.id,
                job_id=job.id,
                seq=0,
                day=state.day,
                phase=state.phase.value,
                status="prepared",
                truth_state=truth,
                public_state=public,
                cursor={"last_event_seq": 0, "decision_count": 0, "decision_ids": []},
            )
        )
        room.current_game_id = state.id
        room.latest_snapshot = None
        room.status = "prepared"
        room.updated_at = time()
        return truth if moderator else public
