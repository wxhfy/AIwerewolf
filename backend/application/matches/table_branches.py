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
        self.ballot_choices = []

    def _local_choice(self, decision, view, options):
        # 先走原策略并消耗同一组随机数，再替换该席的一次选择。狼队会按新提议继续密议。
        base, speech = super()._local_choice(decision, view, options)
        if self.edits is None or self.boundary is None or len(options) < 2:
            return base, speech
        kind = decision.domain_metadata["request_kind"]
        seat = int(view.player_id)
        choices = {o.option_id: o for o in options}
        record = {"day": view.day, "seat": seat, "base": base.option_id, "options": list(choices)}
        if kind == "VOTE":
            # 票权、存活、翻牌与加赛资格由本轮原有决策空间给出，不能沿用实战末态。
            stage = "pk" if self.state.pk_targets else "vote"
            self.ballot_choices.append({**record, "round": stage, "weight": self._vote_weight(view.player_id)})
        elif kind in {"GUARD", "WOLF_TEAM_VOTE", "DIVINE", "WITCH"}:
            stage = "night"
            self.night_choices.append(record)
        else:
            return base, speech
        if self.applied < len(self.edits):
            edit = self.edits[self.applied]
            if (view.day, stage, seat) == (edit["day"], edit.get("round", "night"), edit["seat"]):
                chosen = choices.get(edit["option"])
                if not chosen or chosen == base:
                    raise IllegalMove("请选择这一轮可改用的行动")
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
                raise IllegalMove("这条路线没有到达所选行动")
            result["night_choices"] = self.night_choices
            result["ballot_choices"] = self.ballot_choices
            # 只记录分叉之后模拟狼队的合票目标。公开事件里仍没有密议、查验或夜间提议。
            result["attacks"] = {
                str(e.day): int(e.payload["target_id"])
                for e in self.state.events
                if e.day > self.vote["day"] and e.payload.get("kind") == "wolf_attack_tally"
            }
        return result


def _alternatives(game, vote, target, history, branch, edits, point):
    # 仅重放指定席位当前可改用的行动。候选和上限均来自本轮引擎，不能传入自选行动列表。
    def address(move):
        return move["day"], move.get("round", "night"), move["seat"]

    for choice in branch["night_choices"] + branch["ballot_choices"]:
        if address(choice) != address(point):
            continue
        results = []
        for option in choice["options"]:
            if option == choice["base"]:
                continue
            trial = _Continuation(game, vote, target, [*edits, {**point, "option": option}]).continuation(history)
            results.append(
                {
                    "option": option,
                    "winner": trial["winner"],
                    "attacks": trial["attacks"],
                    "events": [
                        e
                        for e in trial["events"]
                        if e["kind"] in {"day", "night", "death", "news", "reveal", "badge", "end"}
                    ],
                }
            )
        return results
    raise IllegalMove("请从这条路线中选择可比较的行动")


def compare_branches(game: dict, table: dict, vote_seq: int, target: int, plan: dict | None = None) -> dict:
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
    point = plan.get("explore") if plan else None
    if plan is not None:
        if plan["path"] not in {"control", "changed"}:
            raise IllegalMove("请选择原投或改投路线")
        stages = {"night": 0, "vote": 1, "pk": 2}
        previous = (vote["day"], 2 if vote["text"] == "加赛" else 1)
        for edit in plan["edits"] + ([point] if point is not None else []):
            stage = stages.get(edit.get("round", "night"))
            if stage is None or (edit["day"], stage) <= previous:
                raise IllegalMove("请按夜晚、放逐、加赛的顺序，每轮只改一手")
            previous = (edit["day"], stage)
    pair = {}
    for path, choice in (("control", vote["target"]), ("changed", target)):
        edits = plan["edits"] if plan is not None and plan["path"] == path else None
        arm = _Continuation(game, vote, choice, edits).continuation(history)
        if edits is not None and point is not None:
            arm["alternatives"] = _alternatives(game, vote, choice, history, arm, edits, point)
        pair[path] = arm
    return pair
