import { Player, Turn } from "./model";

export const instructions: Record<string, string> = {
  GUARD: "选择今晚要守护的玩家",
  DIVINE: "选择一名玩家查验阵营",
  WOLF_TEAM_VOTE: "选择狼队夜袭目标",
  WITCH: "今晚要使用药剂吗？",
  BOOM: "是否自爆带走一名玩家？",
  SHOOT: "选择猎人技能目标",
  SIGNUP: "要竞选警长吗？",
  BADGE_ELECTION: "投票选出警长",
  BADGE_SPEECH: "请发表竞选宣言",
  TALK: "轮到你发言",
  SHERIFF_CLOSING: "请总结发言并归票",
  LAST_WORDS: "请留下你的遗言",
  VOTE: "选择要放逐的玩家",
  TRANSFER_BADGE: "移交或撕毁警徽",
};
export const verbs: Record<string, string> = {
  guard: "守护",
  divine: "查验",
  attack: "夜袭",
  witch_hold: "不用药",
  witch_save: "使用解药",
  witch_poison: "使用毒药",
  skip: "跳过",
  boom: "自爆带走",
  shoot: "发动技能",
  join: "参加竞选",
  stay: "不上警",
  vote: "投给",
  talk: "结束发言",
};
export const phaseText: Record<string, string> = {
  DAY_BADGE_SIGNUP: "警长竞选",
  DAY_BADGE_SPEECH: "竞选发言",
  DAY_BADGE_ELECTION: "选举投票",
  DAY_PK_SPEECH: "加赛发言",
  DAY_VOTE: "放逐投票",
  DAY_LAST_WORDS: "遗言",
  DAY_SPEECH: "自由发言",
  DAY_SHERIFF_CLOSING: "警长归票",
  DAY_START: "天亮了",
  DAY_RESOLVE: "放逐结算",
  NIGHT_RESOLVE: "夜晚结算",
  HUNTER_SHOOT: "猎人行动",
  BADGE_TRANSFER: "警徽移交",
  WHITE_WOLF_KING_BOOM: "白狼王自爆",
  NIGHT_START: "夜幕降临",
  NIGHT_WOLF_ACTION: "狼队行动",
  NIGHT_WITCH_ACTION: "女巫行动",
  NIGHT_GUARD_ACTION: "守卫行动",
  NIGHT_SEER_ACTION: "预言家行动",
};
export const reasons: Record<string, string> = {
  wolves_reached_parity: "狼人数量已达到或超过存活好人数",
  all_wolves_dead: "所有狼人均已出局",
  all_gods_dead: "所有神职均已出局",
  all_villagers_dead: "所有村民均已出局",
  max_days_reached: "达到本局回合上限",
};
// A continuation begins just after a daytime ballot and can end before the next dawn.
export function isNight(events: Turn[]) {
  return events.findLast((e) => e.kind === "night" || e.kind === "day")?.kind === "night";
}

export function describe(e: Turn, players: Player[]) {
  const who = (seat: number | null) => (seat ? seat + " 号 " + players[seat - 1].name : "");
  const a = who(e.actor),
    b = who(e.target);
  switch (e.kind) {
    case "night":
      return "第 " + e.day + " 夜，天黑请闭眼";
    case "day":
      return "第 " + e.day + " 天，天亮请睁眼";
    case "whisper":
    case "speech":
      return e.text;
    case "check":
      return "查验结果 · " + b + " 是" + e.text;
    case "vote":
      return a + " 投给 " + b;
    case "end":
      return reasons[e.text];
    case "skill":
      return [a, e.text, b].filter(Boolean).join(" ");
    case "badge":
      return e.actor ? [a, e.text, b].join(" ") : b + " " + e.text;
    default:
      return [b, e.text].filter(Boolean).join(" ");
  }
}

// 计票只读已经播到的部分。警选、放逐和加赛各记一轮。
export function ballotRounds(visible: Turn[]) {
  const rounds: {
    title: string;
    last: number;
    targets: Map<number, Turn[]>;
    proof?: { reply: Turn; vote: Turn };
  }[] = [];
  let reply: Turn | undefined;
  for (const e of visible) {
    if (e.pledge) reply = e;
    if (e.kind !== "vote" || !e.target) continue;
    const title = "第 " + e.day + " 天　" + e.text;
    let round = rounds.at(-1);
    if (!round || round.title !== title) {
      round = { title, last: e.seq, targets: new Map() };
      rounds.push(round);
    }
    if (reply && reply.day === e.day && reply.actor === e.actor && e.text === "放逐")
      round.proof = { reply, vote: e };
    round.last = e.seq;
    round.targets.set(e.target, [...(round.targets.get(e.target) || []), e]);
  }
  return rounds;
}

export const total = (votes: Turn[]) => votes.reduce((sum, e) => sum + (e.weight ?? 1), 0);
