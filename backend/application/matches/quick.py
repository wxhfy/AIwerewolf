"""快速桌只推进到下一次主动选择或新一夜。重放已确认指令，不跨请求保留游戏对象。"""

import re
from dataclasses import replace
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import HarnessResult
from backend.agent_harness.contracts import ResolvedAction
from backend.application.matches.timeline import project_timeline
from backend.domains.werewolf.decision_adapter import WerewolfDecisionAdapter
from backend.domains.werewolf.table_bot import choose_move
from backend.domains.werewolf.table_bot import report_text
from backend.domains.werewolf.table_hearing import hearing_plan
from backend.domains.werewolf.table_roleplay import council
from backend.domains.werewolf.table_roleplay import numbers
from backend.domains.werewolf.table_roleplay import profile
from backend.engine.game import GamePaused
from backend.engine.game import WerewolfGame
from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Player
from backend.engine.models import Role
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration
from backend.engine.visibility import PlayerView
from backend.engine.visibility import Visibility

NAMES = ("初雪", "林深", "岚音", "北辰", "长夏", "星野", "白露", "暮川", "青禾", "南柯", "知秋", "云舟")


_QUESTION = re.compile(r"^(\d{1,2})\s*号[，,、 ]*你?(?:这轮|今天)?(?:打算|准备|想|会)?(?:投|票给|出)谁[?？。！!]*$")


class IllegalMove(ValueError):
    pass


class _LocalViews(Visibility):
    """One append-only simulation. Only the local strategy reads these projections."""

    def __init__(self):
        self.cursor = 0
        self.public: list[dict] = []
        self.private: dict[str, list[dict]] = {}

    def _events(self, state: GameState, player_id: str) -> tuple[list[dict], list[dict]]:
        for event in state.events[self.cursor :]:
            if event.visibility == "public":
                self.public.append(event.to_dict())
            elif event.visibility == "private":
                record = event.to_dict()
                for recipient in set(event.visible_to):
                    self.private.setdefault(recipient, []).append(record)
        self.cursor = len(state.events)
        return self.public.copy(), self.private.get(player_id, []).copy()


class _LocalAdapter(WerewolfDecisionAdapter):
    """Reuse only the public prefix. Private evidence is rebuilt from the current player's view."""

    def __init__(self):
        self.cursor = 0
        self.public: tuple[dict, ...] = ()

    def _visible_history(self, view: PlayerView) -> tuple[dict, ...]:
        self.public += self._reasoning_events(view.public_events[self.cursor :])
        self.cursor = len(view.public_events)
        return self.public + self._reasoning_events(view.private_events)


CURRENT_BOT_VERSION = 10


class QuickTable(WerewolfGame):
    pace_phases = False
    reveal_exile = True

    def __init__(
        self,
        seed: int,
        count: int,
        mode: str,
        role: str | None,
        moves: list[dict],
        bot_version: int = CURRENT_BOT_VERSION,
        model_log: list[dict] | None = None,
    ):
        self.bot_version = bot_version
        self.opponent = None
        if model_log is not None:
            # Pages replays the rules with only the Python standard library.
            from backend.application.matches.table_opponent import TableOpponent

            self.opponent = TableOpponent(model_log, len(moves))
        roles = list(get_role_configuration(count))
        self.human = 1 if mode == "play" else None
        if role and (not self.human or role not in roles):
            raise IllegalMove("当前阵容没有这个可选身份")
        players = build_players(roles, seed=seed)
        if role:
            # 从剩余身份独立洗牌，避免把被换下来的身份固定到某个位置。
            roles.remove(Role(role))
            rest = build_players(roles, seed=seed)
            players = [next(p for p in players if p.role == role), *rest]
        for seat, player in enumerate(players, 1):
            player.seat = seat
            player.id = str(seat)
            player.is_ai = seat != self.human
            player.agent_type = "local" if player.is_ai else "human"
        super().__init__(players=players, seed=seed, max_days=10)
        for player in players:
            player.name = NAMES[player.seat - 1] if player.is_ai else "你"
        self.visibility = _LocalViews()
        self.decision_adapter = _LocalAdapter()
        self.moves = moves
        self.cursor = 0
        self.prompt = None
        self.citation = None
        self.entropy = Random(seed ^ 0xCAFE)
        self._council_seed = seed ^ 0xCE12

    def _select(self, kind: str, options: list[ActionOption]) -> tuple[ActionOption, str]:
        if self.cursor == len(self.moves):
            self.prompt = {
                "kind": kind,
                "phase": self.state.phase.value,
                "options": [
                    {
                        "id": o.option_id,
                        "type": o.action_type,
                        "target": int(o.parameters["target_id"]) if "target_id" in o.parameters else None,
                        **({"evidence": o.parameters["evidence"]} if o.action_type == "cite" else {}),
                    }
                    for o in options
                ],
            }
            raise GamePaused(kind)
        move = self.moves[self.cursor]
        option = next((o for o in options if o.option_id == move["option"]), None)
        speech = move.get("speech", "").strip()
        if not option or (option.action_type in {"talk", "press"}) != bool(speech) or len(speech) > 140:
            raise IllegalMove("请选择本轮有效动作，发言不能为空")
        self.cursor += 1
        return option, speech

    def _begin_night(self):
        if self.state.day:
            self._select("CONTINUE", [ActionOption("next", "next")])
        super()._begin_night()

    def _pick_badge_candidates(self, alive: list[Player]) -> list[Player]:
        # 不能从上警名单反推隐藏身份。
        bots = [p for p in alive if p.is_ai]
        candidates = self.entropy.sample(bots, min(len(bots), 2 if self.human else 3))
        if any(not p.is_ai for p in alive):
            choice, _ = self._select("SIGNUP", [ActionOption("stay", "stay"), ActionOption("join", "join")])
            if choice.option_id == "join":
                candidates.append(self.state.player(str(self.human)))
        return candidates

    def _batch_ask(self, players, request):
        # 投票结果仍由引擎在收齐所有选择后一次性发布。
        return [self._ask(p, request) for p in players]

    def _discussion(self, player, options):
        # Asking consumes one move, but the normal speech is still available afterwards.
        ask = [
            ActionOption(f"ask:{p.id}", "ask", {"target_id": p.id})
            for p in self.state.alive_players
            if p.is_ai and not (self.state.abilities.idiot_revealed and p.role == Role.IDIOT)
        ]
        press = [
            ActionOption("press:" + o.parameters["target_id"], "press", {"respondent": o.parameters["target_id"]})
            for o in ask
            if self.bot_version >= 5
        ]
        chosen, speech = self._select("TALK", [*options, *ask, *press])
        target = chosen.parameters.get("target_id")
        if chosen.action_type == "press":
            target = chosen.parameters["respondent"]
        match = (
            _QUESTION.fullmatch(numbers(speech) if self.bot_version >= 5 else speech)
            if chosen.action_type == "talk"
            else None
        )
        if match and f"ask:{int(match[1])}" in {o.option_id for o in ask}:
            target = str(int(match[1]))
        if not target:
            return chosen, speech
        self._exchange(player, target, speech, "pledge", chosen.action_type == "press")
        if press:
            for _ in range(2):
                chosen, speech = self._select("TALK", [*options, *press])
                if chosen.action_type == "talk":
                    return chosen, speech
                self._exchange(player, chosen.parameters["respondent"], speech, "retort", True)
        return self._select("TALK", options)

    def _exchange(self, player, target, speech, kind, free):
        respondent = self.state.player(target)
        addressed = free or (self.opponent and self.opponent.seat == respondent.seat)
        self._log(
            EventType.CHAT_MESSAGE,
            "public",
            {
                "actor_id": player.id,
                "actor_name": player.name,
                "speech": speech or f"{target}号，你今天打算投谁？",
                **({"kind": "question", "target_id": target} if addressed else {}),
            },
        )
        # Use the respondent's view, never the questioner's private checks.
        view = self.visibility.for_player(self.state, target)
        request = self.decision_adapter.build_request(
            self.state, respondent, view, "TALK", agent_definition_id=respondent.agent_type
        )
        candidates = [
            ActionOption(f"{kind}:{p['id']}", "retort" if free else "pledge", {"target_id": p["id"]})
            for p in view.players
            if p["alive"] and p["id"] != target
        ]
        pledge, reply = choose_move(self._strategy(request, view), candidates, self.entropy)
        # A free model reply makes no structured promise about the local bot's target.
        model_reply = self.opponent and self.opponent.choose(request, self.cursor)
        self._log(
            EventType.CHAT_MESSAGE,
            "public",
            {
                "actor_id": target,
                "actor_name": respondent.name,
                "speech": model_reply[1] if model_reply else reply,
                **({} if model_reply else {"kind": kind, "target_id": pledge.parameters["target_id"]}),
            },
        )

    def _council(self, view, options, automatic=None):
        pack = [p["id"] for p in view.known_wolves if p["alive"]]
        if len(pack) < 2:
            return automatic or self._select("WOLF_TEAM_VOTE", options)
        targets = [o.parameters["target_id"] for o in options if o.parameters.get("target_id")]
        claims = [
            p
            for p in targets
            if any(
                e["type"] == "CHAT_MESSAGE"
                and e["payload"]["actor_id"] == p
                and re.search("我[是跳]预言家", report_text(e["payload"]["speech"], self.bot_version))
                for e in view.public_events
            )
        ]
        revealed = {e["payload"]["player_id"] for e in view.public_events if e["payload"].get("notice") == "idiot"}

        def discuss(order, actor, target):
            for tag, speaker, seat, text in council(order, actor, target, pack, claims):
                self._log(
                    EventType.PRIVATE_INFO,
                    "private",
                    {"kind": tag, "actor_id": speaker, "target_id": seat, "speech": text},
                    visible_to=pack,
                )

        if automatic:
            if pack[0] == view.player_id and all(self.state.player(p).is_ai for p in pack):
                target = automatic[0].parameters.get("target_id")
                if target:
                    discuss("plot", pack[0], target)
                    rivals = [p for p in targets if p != target and p not in revealed]
                    # Keep the plan independent of the lowest seat's personality
                    # and do not consume draws reserved for later actions.
                    pair = None
                    if self.bot_version >= 7 and view.day == 1 and len(view.players) in {8, 9}:
                        if self.bot_version >= 9:
                            plan = Random(self._council_seed)
                            if plan.random() < 0.55:
                                pair = plan.sample(pack, 2)
                        elif profile(pack[0])["resolve"] >= 2:
                            pair = pack[:2]
                    if pair:
                        discuss("gold", *pair)
                    elif view.day == 1 and rivals and profile(pack[1])["counter"] >= 1:
                        discuss("bluff", pack[1], self.entropy.choice(rivals) if self.bot_version >= 7 else rivals[-1])
                    elif view.day > 1:
                        discuss("cover", pack[0], pack[0])
            return automatic
        proposals = [ActionOption("plot:" + p, "plot") for p in targets]
        tactics = [ActionOption(f"bluff:{p}:{t}", "bluff") for p in pack[1:] for t in targets if t not in revealed]
        if self.bot_version >= 7:
            tactics += [ActionOption(f"gold:{p}:{t}", "gold") for p in pack[1:] for t in pack if p != t]
        tactics += [ActionOption("cover:" + p, "cover") for p in pack if any(ally != p for ally in pack[1:])]
        while True:
            chosen, speech = self._select("WOLF_TEAM_VOTE", [*options, *proposals, *tactics])
            if chosen.action_type not in {"plot", "cover", "bluff", "gold"}:
                return chosen, speech
            order, *args = chosen.option_id.split(":")
            discuss(order, args[0] if order in {"bluff", "gold"} else view.player_id, args[-1])
            if order == "plot":
                proposals = []
            else:
                tactics = []

    def _vote_phase(self):
        if self.bot_version >= 6 and self.human and not self.state.pk_targets and not self._phase_done(Phase.DAY_VOTE):
            self.citation = None
            voters = {p.seat for p in self._eligible_day_voters()}
            alive = {p.seat for p in self.state.alive_players}
            plan = hearing_plan(self._timeline(), self.state.day, self.human, voters, alive, self.bot_version)
            if plan:
                self._set_phase(Phase.DAY_VOTE)
                challenger, evidence = plan
                self._hearing_line(
                    challenger,
                    "question",
                    "1号，我还是怀疑你。还有哪句原话，你希望大家开票前再听一次？",
                    target_id=str(self.human),
                )
                options = [
                    ActionOption(
                        f"cite:{item['seq']}", "cite", {"evidence": {"seq": item["seq"], "subject": item["subject"]}}
                    )
                    for item in evidence
                ]
                choice, _ = self._select("HEARING", [*options, ActionOption("pass", "pass")])
                if choice.action_type == "cite":
                    picked = choice.parameters["evidence"]
                    support = next(e["support"] for e in evidence if e["seq"] == picked["seq"])
                    self.citation = (challenger, picked["subject"], support)
                    self._hearing_line(self.human, "cite", "请回听这句原话，再决定你那一票。", reference=picked["seq"])
                    self._hearing_line(challenger, "reply", "好，话先记下。等大家都交票了再看。")
        return super()._vote_phase()

    def _hearing_line(self, seat, tag, speech, **detail):
        self._log(
            EventType.CHAT_MESSAGE,
            "public",
            {"actor_id": str(seat), "speech": speech, "kind": "hearing_" + tag, **detail},
        )

    def _consider_citation(self, view, player, chosen, options):
        # The quotation never overrides facts known by this voter or the legal tally.
        challenger, subject, support = self.citation
        target = str(subject)
        if (
            player.seat != challenger
            or chosen.parameters.get("target_id") != str(self.human)
            or support < (2 if profile(challenger)["resolve"] >= 3 else 1)
            or any(wolf["id"] == target for wolf in view.known_wolves)
        ):
            return chosen
        for event in view.private_events:
            fact = event["payload"]
            if fact.get("kind") == "seer_result" and (
                fact["target_id"] == str(self.human)
                and fact["is_wolf"]
                or fact["target_id"] == target
                and not fact["is_wolf"]
            ):
                return chosen
        return next((o for o in options if o.parameters.get("target_id") == target), chosen)

    def _strategy(self, request, view):
        metadata = {**request.domain_metadata, "bot_version": self.bot_version}
        for event in view.public_events:
            if event["type"] == "SYSTEM_MESSAGE" and event["payload"].get("notice") == "idiot":
                metadata["revealed_idiot"] = event["payload"]["player_id"]
                break
        if self.bot_version >= 3 and request.domain_metadata["request_kind"] == "WOLF_TEAM_VOTE":
            metadata["pack_proposal"] = next(
                (
                    e["payload"]["target_id"]
                    for e in view.private_events
                    if e["day"] == view.day and e["payload"].get("kind") == "wolf_attack_vote"
                ),
                None,
            )
        return replace(request, domain_metadata=metadata)

    def _local_choice(self, decision, view, options):
        return choose_move(self._strategy(decision, view), options, self.entropy)

    def _ask(self, player, request, *, many=False):
        view = self.visibility.for_player(self.state, player.id)
        if request == "BOOM":
            # 询问时仍处于发言阶段，行动目标为存活的其他玩家。
            view.legal_targets.extend(p for p in view.players if p["alive"] and p["id"] != player.id)
        decision = self.decision_adapter.build_request(
            self.state, player, view, request, agent_definition_id=player.agent_type
        )
        options = [o for o in decision.action_space.options if o.action_type != "witch_save_and_poison"]
        origin = {"source": player.agent_type}
        if player.is_ai:
            chosen, speech = self._local_choice(decision, view, options)
            if request == "VOTE" and self.citation and not self.state.pk_targets:
                chosen = self._consider_citation(view, player, chosen, options)
            if self.bot_version >= 5 and request == "WOLF_TEAM_VOTE":
                self._council(view, options, (chosen, speech))
            # Consume local RNG on replay and on failure identically.
            if self.opponent and (choice := self.opponent.choose(decision, self.cursor)):
                chosen, speech = choice
                origin = {"source": "agent_harness", "provider": self.opponent.provider}
            elif self.opponent and self.opponent.supports(decision):
                origin["fallback_used"] = True
        elif self.bot_version >= 5 and request == "WOLF_TEAM_VOTE":
            chosen, speech = self._council(view, options)
        elif self.bot_version >= 3 and request == "TALK" and self.state.phase == Phase.DAY_SPEECH:
            chosen, speech = self._discussion(player, options)
        else:
            chosen, speech = self._select(request, options)
        action = ResolvedAction(
            chosen.option_id,
            chosen.action_type,
            chosen.parameters,
            {"speech": speech},
            metadata=origin,
        )
        result = HarnessResult("completed", action, (), (), 0)
        decisions = self.decision_adapter.to_engine_decisions(player, decision, result)
        return decisions if many else decisions[0]

    def play_turn(self) -> dict:
        state = self.play_until_blocked()
        if self.cursor != len(self.moves):
            raise IllegalMove("对局已经结束")
        watch = not self.human
        players = []
        viewer = state.player(str(self.human)) if self.human else None
        for p in state.players:
            item = {"seat": p.seat, "name": p.name}
            known = watch or p is viewer or (viewer.alignment == Alignment.WOLF and p.alignment == Alignment.WOLF)
            if known or state.winner:
                item["known"] = known
                item["role"] = p.role.value
            if self.bot_version >= 5 and p.is_ai:
                voice = profile(p.seat)
                item.update(style=voice["style"], habit=voice["habit"])
            players.append(item)
        return {
            "players": players,
            "model_opponent": self.opponent.project() if self.opponent else None,
            "human": self.human,
            "prompt": self.prompt,
            "revision": self.cursor,
            "winner": state.winner.value if state.winner else None,
            "events": self._timeline(),
        }

    def _timeline(self) -> list[dict]:
        return project_timeline(
            (e.to_dict() for e in self.state.events),
            {str(p.id): p.seat for p in self.state.players},
            self.human,
        )
