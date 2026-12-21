import { leaders } from "./ballotReplay";
import type { Turn } from "./model";

// 这里只接受当前座号与公开记录，不需要牌面、历史存档或其他玩家的选择。
export function votePlan(
  seats: number[],
  human: number,
  targets: number[],
  visible: Turn[],
  day: number,
) {
  const publicEvents = visible.filter((e) => !e.private);
  const runoff = publicEvents.some((e) => e.day === day && e.phase === "DAY_PK_SPEECH");
  const sheriff = publicEvents.findLast((e) => e.kind === "badge")?.target;
  const dead = new Set(publicEvents.filter((e) => e.kind === "death").map((e) => e.target));
  const revealed = new Set(publicEvents.filter((e) => e.kind === "reveal").map((e) => e.target));
  const alive = seats.filter((s) => !dead.has(s));
  const others = alive.filter((s) => s !== human && !revealed.has(s) && !(runoff && targets.includes(s)));
  const weight = (s: number) => (s === sheriff ? 1.5 : 1);
  const candidates = runoff ? targets : alive;
  const optionsFor = (voter: number) => candidates.filter((s) => s !== voter);
  const pledges: Record<number, number> = {};
  if (!runoff) {
    for (const e of publicEvents) {
      if (e.kind !== "speech" || e.day !== day || !e.actor || !others.includes(e.actor)) continue;
      // 回答追问时也可能附带怀疑对象。只收录本人明确说出口的报票和改投。
      const to = e.retort ?? e.pledge;
      if (!to || !optionsFor(e.actor).includes(to)) continue;
      const call = /(?:^|[，。！？])我(?:改)?投(\d{1,2})号(?:[，。！]|$)/.exec(e.text);
      if (Number(call?.[1]) === to) pledges[e.actor] = to;
    }
  }
  function calculate(guesses: Record<number, number>) {
    const base = new Map<number, number>();
    const unassigned = new Set<number>();
    let remaining = 0;
    for (const voter of others) {
      const to = guesses[voter];
      if (optionsFor(voter).includes(to)) base.set(to, (base.get(to) ?? 0) + weight(voter));
      else {
        unassigned.add(voter);
        remaining += weight(voter);
      }
    }
    function describe(tally: Map<number, number>) {
      const high = leaders(tally);
      const who = high.join("、") + " 号";
      if (unassigned.size) {
        if (high.length > 1) return who + "暂时平票";
        // 按假设固定已填的票。剩下的人即使集中投给同一席，也不能投自己。
        const canTie = candidates.some((seat) => {
          const available = remaining - (unassigned.has(seat) ? weight(seat) : 0);
          return seat !== high[0] && (tally.get(seat) ?? 0) + available >= tally.get(high[0])!;
        });
        return who + (canTie ? "暂领先" : "无法被追平");
      }
      // 身份尚未揭晓，只算到计票，不能提前判定出局或翻牌。
      if (high.length === 1) return who + "最高票";
      return runoff ? "再次平票，无人出局" : who + "进入加赛";
    }
    const rows = targets.map((target) => {
      const tally = new Map(base);
      const before = base.get(target) ?? 0;
      const votes = before + weight(human);
      tally.set(target, votes);
      return { target, before, votes, result: describe(tally) };
    });
    return { rows, unknown: unassigned.size, remaining };
  }
  return { others, human, sheriff, weight, optionsFor, pledges, runoff, calculate };
}
