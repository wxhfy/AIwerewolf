"""Paired continuations of one completed quick-table ballot. Never persist a simulated move."""

from dataclasses import replace

from backend.application.matches.quick import IllegalMove
from backend.application.matches.quick import QuickTable


class ReplayMismatch(ValueError):
    pass


class _Continuation(QuickTable):
    def __init__(self, game, vote, target, edits=None):
        super().__init__(**game)
        if self.opponent:
            self.opponent.replay_only = True
        self.vote = vote
        self.target = target
        self.boundary = None
        self.edits = edits
        self.applied = 0
        self.night_choices = []

    def _local_choice(self, decision, view, options):
        # 先走原策略并消耗同一组随机数，再替换该席的一次选择。狼队会按新提议继续密议。
        base, speech = super()._local_choice(decision, view, options)
        if (
            self.edits is None
            or self.boundary is None
            or decision.domain_metadata["request_kind"] not in {"GUARD", "WOLF_TEAM_VOTE", "DIVINE", "WITCH"}
            or len(options) < 2
        ):
            return base, speech
        seat = int(view.player_id)
        choices = {o.option_id: o for o in options}
        self.night_choices.append({"day": view.day, "seat": seat, "base": base.option_id, "options": list(choices)})
        if self.applied < len(self.edits):
            edit = self.edits[self.applied]
            if (view.day, seat) == (edit["day"], edit["seat"]):
                chosen = choices.get(edit["option"])
                if not chosen or chosen == base:
                    raise IllegalMove("请选择该夜可改用的行动")
                self.applied += 1
                return chosen, ""
        return base, speech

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
        result = {"winner": self.state.winner.value, "events": [dict(e, seq=i) for i, e in enumerate(public, 1)]}
        if self.edits is not None:
            if self.applied != len(self.edits):
                raise IllegalMove("这条路线没有到达所选夜间行动")
            result["night_choices"] = self.night_choices
        return result


def compare_branches(game: dict, table: dict, vote_seq: int, target: int, night_plan: dict | None = None) -> dict:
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
    if night_plan is not None:
        if night_plan["path"] not in {"control", "changed"}:
            raise IllegalMove("请选择原投或改投路线")
        previous = vote["day"]
        for edit in night_plan["edits"]:
            if edit["day"] <= previous:
                raise IllegalMove("请按先后顺序每夜只改一手")
            previous = edit["day"]
    pair = {}
    for path, choice in (("control", vote["target"]), ("changed", target)):
        edits = night_plan["edits"] if night_plan is not None and night_plan["path"] == path else None
        pair[path] = _Continuation(game, vote, choice, edits).continuation(history)
    return pair
