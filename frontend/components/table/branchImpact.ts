import { wolf, type Player } from "./model";
import type { Branch, ReplayChoice, ReplayEdit } from "./transport";

// A fork can enter a revote on the same day. Only offer decisions later than the last accepted edit.
export function choicesAfter(branch: Branch, last?: ReplayEdit): ReplayChoice[] {
  if (!branch.night_choices || !branch.ballot_choices || !branch.attacks) throw new Error("Incomplete replay");
  const order = (move: ReplayChoice | ReplayEdit) => move.day * 3 + { night: 0, vote: 1, pk: 2 }[move.round];
  return [
    ...branch.night_choices.map(c => ({ ...c, round: "night" as const })),
    ...branch.ballot_choices,
  ].filter(c => !last || order(c) > order(last)).sort((a, b) => order(a) - order(b));
}

// The wolf vote, its actual target and those who died can all be different.
// Report the simulated tally and public consequences separately; never infer a kill from an attack.
function outcomes(branch: Branch, players: Player[]) {
  const rows = new Map<string, { time: number; entries: string[]; value: string }>();
  const seat = (n: number) => n + " 号" + (wolf(players[n - 1].role) ? "狼" : "好人");
  function record(day: number, night: boolean, kind: string, value: string) {
    const label = "第 " + day + (night ? " 夜" : " 天") + " · " + kind;
    const entries = rows.get(label)?.entries ?? [];
    entries.push(value);
    if (kind === "出局") entries.sort((a, b) => parseInt(a) - parseInt(b));
    rows.set(label, { time: day * 2 + (night ? 0 : 1), entries, value: entries.join("、") });
  }
  for (const [day, target] of Object.entries(branch.attacks ?? {})) {
    record(Number(day), true, "夜袭", target + " 号");
  }
  let night = false;
  for (const event of branch.events) {
    const { day, kind, target, phase, text } = event;
    if (kind === "night" || kind === "day") night = kind === "night";
    if (kind === "death" && target) record(day, night, text.startsWith("被放逐") ? "放逐" : "出局", seat(target));
    if (kind === "reveal" && target) record(day, night, "翻牌", seat(target));
    if (kind === "badge") record(day, night, "警徽", target ? target + " 号" : "撕毁");
    if (kind === "news" && phase === "DAY_PK_SPEECH") record(day, night, "加赛", "平票");
  }
  return rows;
}

export function impact(before: Branch, after: Branch, players: Player[]) {
  const a = outcomes(before, players);
  const b = outcomes(after, players);
  return [...new Set([...a.keys(), ...b.keys()])]
    .filter(key => a.get(key)?.value !== b.get(key)?.value)
    .map(key => ({
      key,
      time: (a.get(key) ?? b.get(key))!.time,
      before: a.get(key)?.value ?? "未发生",
      after: b.get(key)?.value ?? "未发生",
    }))
    .sort((left, right) => left.time - right.time);
}

export const camp = (winner: string) => winner === "wolf" ? "狼队胜" : "好人胜";

const actionVerbs: Record<string, string> = {
  vote: "投给", attack: "提议夜袭", divine: "查验", guard: "守护", "witch:poison": "毒杀", "witch:save": "救下",
};

export function actionName(option: string) {
  if (option === "witch:hold") return "保留药剂";
  const split = option.lastIndexOf(":");
  return actionVerbs[option.slice(0, split)] + " " + option.slice(split + 1) + " 号";
}

export function roundName(move: ReplayEdit | ReplayChoice) {
  return "第 " + move.day + { night: " 夜", vote: " 天放逐", pk: " 天加赛" }[move.round];
}
