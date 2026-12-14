"""快速桌只推进到下一次主动选择或新一夜。重放已确认指令，不跨请求保留游戏对象。"""

from dataclasses import replace
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import HarnessResult
from backend.agent_harness.contracts import ResolvedAction
from backend.domains.werewolf.table_bot import choose_move
from backend.engine.game import GamePaused
from backend.engine.game import WerewolfGame
from backend.engine.models import Alignment
from backend.engine.models import Player
from backend.engine.models import Role
from backend.engine.rules import build_players
from backend.engine.rules import get_role_configuration

NAMES = ("初雪", "林深", "岚音", "北辰", "长夏", "星野", "白露", "暮川", "青禾", "南柯", "知秋", "云舟")


NOTICES = {
    "sheriff": ("badge", "当选警长"),
    "quiet_night": ("news", "昨夜是平安夜"),
    "tie": ("news", "票数相同，进入加赛发言"),
    "tie_again": ("news", "再次平票，今天无人出局"),
    "idiot": ("reveal", "白痴翻牌，失去投票权"),
    "exile": ("news", "得票最高，请留遗言"),
}


class IllegalMove(ValueError):
    pass


class QuickTable(WerewolfGame):
    pace_phases = False
    reveal_exile = True

    def __init__(self, seed: int, count: int, mode: str, role: str | None, moves: list[dict], bot_version: int = 2):
        self.bot_version = bot_version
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
        self.moves = moves
        self.cursor = 0
        self.prompt = None
        self.entropy = Random(seed ^ 0xCAFE)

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
                    }
                    for o in options
                ],
            }
            raise GamePaused(kind)
        move = self.moves[self.cursor]
        option = next((o for o in options if o.option_id == move["option"]), None)
        speech = move.get("speech", "").strip()
        if not option or (option.action_type == "talk") != bool(speech):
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

    def _ask(self, player, request, *, many=False):
        view = self.visibility.for_player(self.state, player.id)
        if request == "BOOM":
            # 询问时仍处于发言阶段，行动目标为存活的其他玩家。
            view.legal_targets.extend(p for p in view.players if p["alive"] and p["id"] != player.id)
        decision = self.decision_adapter.build_request(
            self.state, player, view, request, agent_definition_id=player.agent_type
        )
        options = [o for o in decision.action_space.options if o.action_type != "witch_save_and_poison"]
        if player.is_ai:
            if self.bot_version == 1:
                decision = replace(decision, domain_metadata={**decision.domain_metadata, "bot_version": 1})
            # 通用决策历史会过滤系统消息。快速桌只补充当事人已看见的公开翻牌。
            for event in view.public_events:
                if event["type"] == "SYSTEM_MESSAGE" and event["payload"].get("notice") == "idiot":
                    decision = replace(
                        decision,
                        domain_metadata={**decision.domain_metadata, "revealed_idiot": event["payload"]["player_id"]},
                    )
                    break
            chosen, speech = choose_move(decision, options, self.entropy)
        else:
            chosen, speech = self._select(request, options)
        action = ResolvedAction(
            chosen.option_id,
            chosen.action_type,
            chosen.parameters,
            {"speech": speech},
            metadata={"source": player.agent_type},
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
            players.append(item)
        return {
            "players": players,
            "human": self.human,
            "prompt": self.prompt,
            "revision": self.cursor,
            "winner": state.winner.value if state.winner else None,
            "events": self._timeline(),
        }

    def _timeline(self) -> list[dict]:
        """显式投影，屏蔽未授权夜间行动、死亡原因、角色分配、决策元数据和隐藏序号。"""
        events = []
        for event in self.state.events:
            private = event.visibility == "private"
            if private and self.human and str(self.human) not in event.visible_to:
                continue
            data = event.payload
            phase, kind = event.phase.value, event.type.value
            text = ""
            actor = target = None
            if kind == "PHASE_CHANGED" and phase in {"NIGHT_START", "DAY_START"}:
                kind = "night" if phase == "NIGHT_START" else "day"
            elif kind == "CHAT_MESSAGE":
                kind, actor, text = "speech", data["actor_id"], data["speech"]
            elif kind == "VOTE_CAST":
                kind, actor, target = "vote", data["voter_id"], data["target_id"]
                text = "选警长" if data.get("badge_election") else "加赛" if data.get("is_pk_vote") else "放逐"
            elif kind == "PLAYER_DIED":
                kind, target = "death", data["player_id"]
                camp = data.get("revealed_camp")
                text = ("被放逐，属于狼队" if camp == "wolf" else "被放逐，属于好人阵营") if camp else "出局"
            elif kind == "NIGHT_ACTION" and private:
                kind, actor, target = "skill", data["actor_id"], data.get("target_id")
                text = {
                    "guard": "守护",
                    "witch_save": "使用解药救下",
                    "witch_poison": "使用毒药",
                    "attack": "提议夜袭",
                    "skip": "保留药剂",
                }.get(data["action_type"])
                if not text:
                    continue
            elif kind == "PRIVATE_INFO" and data.get("kind") == "seer_result":
                kind, target = "check", data["target_id"]
                actor = event.visible_to[0] if event.visible_to else None
                text = "狼人" if data["is_wolf"] else "好人"
            elif kind == "PRIVATE_INFO" and data.get("kind") == "wolf_attack_tally":
                kind, target, text = "skill", data["target_id"], "狼队决定夜袭"
            elif kind == "HUNTER_SHOT":
                kind, actor, target, text = "skill", data["hunter_id"], data["target_id"], "发动猎人技能"
            elif kind == "WHITE_WOLF_KING_BOOM":
                kind, actor, target, text = "skill", data["boom_player_id"], data["target_id"], "自爆带走"
            elif kind == "SYSTEM_MESSAGE":
                if "from_id" in data:
                    kind, actor, target = "badge", data["from_id"], data["to_id"]
                    text = "移交警徽" if target else "撕毁警徽"
                elif data.get("notice") in NOTICES:
                    kind, text = NOTICES[data["notice"]]
                    target = data.get("player_id")
                else:
                    continue
            elif kind == "GAME_END":
                kind, text = "end", data["reason"]
            else:
                continue
            events.append(
                {
                    "seq": len(events) + 1,
                    "day": event.day,
                    "phase": phase,
                    "kind": kind,
                    "actor": int(actor) if actor else None,
                    "target": int(target) if target else None,
                    "text": text,
                    "private": private,
                    **({"weight": data.get("vote_weight", 1)} if kind == "vote" else {}),
                }
            )
        return events
