"""Paired continuations of one completed quick-table ballot. Never persist a simulated move."""

from dataclasses import replace

from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable


class ReplayMismatch(ValueError):
    pass


class _Continuation(QuickTable):
    def __init__(self, game, vote, target):
        super().__init__(**game)
        if self.opponent:
            self.opponent.replay_only = True
        self.vote = vote
        self.target = target
        self.boundary = None

    def _select(self, kind, options):
        if self.boundary is None:
            return super()._select(kind, options)
        if kind != "CONTINUE":
            raise ReplayMismatch
        return options[0], ""

    def _batch_ask(self, players, request):
        # Collect simultaneous decisions (including the original RNG draws) before editing.
        decisions = super()._batch_ask(players, request)
        if (
            self.boundary is not None
            or request != "VOTE"
            or self.state.day != self.vote["day"]
            or bool(self.state.pk_targets) != (self.vote["text"] == "加赛")
        ):
            return decisions
        for i, decision in enumerate(decisions):
            if decision.actor_id != str(self.vote["actor"]):
                continue
            if decision.target_id != str(self.vote["target"]):
                raise ReplayMismatch
            edited = replace(decision, target_id=str(self.target))
            if not self.validator.validate(self.state, edited):
                raise IllegalMove("请选择本轮可改投的座位")
            decisions[i] = edited
            self.boundary = len(self._timeline()) + len(decisions)
            if self.human:
                player = self.state.player(str(self.human))
                player.is_ai = True
                player.agent_type = "local"
            self.human = self.citation = self.opponent = None
            return decisions
        raise ReplayMismatch

    def continuation(self, history):
        viewer = self.human
        self.play_until_blocked()
        if not self.state.winner or self.boundary is None:
            raise ReplayMismatch
        self.human = viewer
        events = self._timeline()
        expected = history[: self.boundary]
        expected[self.vote["seq"] - 1] = {**self.vote, "target": self.target}
        if events[: self.boundary] != expected:
            raise ReplayMismatch
        public = (e for e in events[self.boundary :] if not e["private"])
        return {"winner": self.state.winner.value, "events": [dict(e, seq=i) for i, e in enumerate(public, 1)]}


def compare_branches(game: dict, table: dict, vote_seq: int, target: int) -> dict:
    history = table["events"]
    if not table["winner"] or not 1 <= vote_seq <= len(history):
        raise IllegalMove("请从终局复盘选择一票")
    vote = history[vote_seq - 1]
    if (
        vote["kind"] != "vote"
        or vote["phase"] != "DAY_VOTE"
        or vote["text"] not in {"放逐", "加赛"}
        or vote["target"] == target
        or not 1 <= target <= game["count"]
    ):
        raise IllegalMove("请选择另一位放逐或加赛对象")
    return {
        "control": _Continuation(game, vote, vote["target"]).continuation(history),
        "changed": _Continuation(game, vote, target).continuation(history),
    }
