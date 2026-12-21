import type { Player, Turn } from "./model";
import { ballotRounds, total } from "./narration";

type Round = ReturnType<typeof ballotRounds>[number];

export function leaders(tally: Map<number, number>) {
  const high = Math.max(...tally.values());
  return [...tally.keys()].filter((seat) => tally.get(seat) === high).sort((a, b) => a - b);
}

// Only called at the end of playback. Reconstruct eligibility at the time of the
// ballot, before any deaths, reveals or badge transfers later in the recording.
export function voteTrial(round: Round, previous: Round | undefined, players: Player[], visible: Turn[]) {
  const votes = [...round.targets.values()].flat().sort((a, b) => a.seq - b.seq);
  const first = votes[0];
  if (!first || first.phase !== "DAY_VOTE" || players.some((p) => !p.role)) return;
  const pk = first.text === "加赛";
  if (!pk && first.text !== "放逐") return;
  const before = visible.filter((e) => e.seq < first.seq);
  const departed = new Set(before.filter((e) => e.kind === "death").map((e) => e.target));
  const revealed = new Set(before.filter((e) => e.kind === "reveal").map((e) => e.target));
  const alive = players.map((p) => p.seat).filter((s) => !departed.has(s));
  let candidates = alive;
  if (pk) {
    if (!previous) return;
    const opening = [...previous.targets.values()].flat()[0];
    if (opening?.day !== first.day || opening.text !== "放逐") return;
    candidates = leaders(new Map([...previous.targets].map(([seat, ballots]) => [seat, total(ballots)])));
    if (candidates.length < 2 || candidates.some((s) => departed.has(s))) return;
  }
  const expected = new Set(alive.filter((s) => !revealed.has(s) && !(pk && candidates.includes(s))));
  for (const v of votes) {
    if (!v.actor || !v.target || !expected.delete(v.actor) || v.actor === v.target ||
        !candidates.includes(v.target) || (v.weight !== 1 && v.weight !== 1.5)) return;
  }
  if (expected.size || votes.filter((v) => v.weight === 1.5).length > 1) return;

  function calculate(voter?: number, target?: number) {
    const tally = new Map<number, number>();
    for (const v of votes) {
      const seat = v.actor === voter && target ? target : v.target!;
      tally.set(seat, (tally.get(seat) ?? 0) + v.weight!);
    }
    const top = leaders(tally);
    const seat = top[0];
    const immune = players.find((p) => p.seat === seat)?.role === "Idiot" && !revealed.has(seat);
    if (top.length > 1) {
      return pk
        ? { resolution: "no_exile", result: "再次平票，无人出局", tally }
        : { resolution: "pk_required", result: top.join("、") + " 号进入加赛", tally };
    }
    return immune
      ? { resolution: "idiot_revealed", result: seat + " 号翻牌留场", tally }
      : { resolution: "exile", result: seat + " 号出局", tally };
  }

  const alternatives = (v: Turn) => candidates.filter((s) => s !== v.actor && s !== v.target);
  const choices = votes.filter((v) => alternatives(v).length);
  if (!choices.length) return;
  return { choices, alternatives, original: calculate(), calculate };
}

// 完整终局才能生成题目。先遍历全部合法改法，再抽取至多一个正例和两个反例。
// 如果没有一票能奏效，换成票差题，验算阵营能做到的最好结果。
export function votePuzzle(trial: NonNullable<ReturnType<typeof voteTrial>>, players: Player[]) {
  if (players.some(p => !p.role)) return;
  const wolves = new Set(players.filter(p => p.role === "Werewolf" || p.role === "WhiteWolfKing").map(p => p.seat));
  const top = leaders(trial.original.tally)[0];
  const save = trial.original.resolution === "exile" && wolves.has(top) ? top : null;
  const moves = trial.choices.filter(v => wolves.has(v.actor!) === (save !== null)).flatMap(v =>
    trial.alternatives(v).map(target => {
      const voter = v.actor!;
      const { tally, resolution, result } = trial.calculate(voter, target);
      const out = resolution === "exile" ? leaders(tally)[0] : null;
      const works = save ? out !== save : out !== null && wolves.has(out);
      return { voter, from: v.target!, target, weight: v.weight!, works, result, tally };
    })
  );
  if (!moves.length) return;

  // 明票决定展示顺序，重开复盘时不换题，不消耗对局随机数。
  const offset = trial.choices.reduce((n, v) => n + v.actor! * v.target! + v.seq, 0);
  const index = offset % moves.length;
  const ordered = [...moves.slice(index), ...moves.slice(0, index)];
  const hits = ordered.filter(m => m.works);
  if (hits.length) {
    const options = ordered.filter(m => !m.works).slice(0, 2);
    options.splice(offset % (options.length + 1), 0, hits[0]);
    return { save, possible: hits.length, total: moves.length, options, closest: null };
  }

  const seat = save ?? ordered.filter(m => wolves.has(m.target)).sort((a, b) =>
    (trial.original.tally.get(b.target) ?? 0) - (trial.original.tally.get(a.target) ?? 0)
  )[0]?.target;
  if (!seat) return;
  const closest = ordered.map(move => {
    const votes = move.tally.get(seat) ?? 0;
    const other = Math.max(0, ...Array.from(move.tally, ([s, n]) => s === seat ? 0 : n));
    return { move, votes, other, gap: Math.abs(other - votes) };
  }).sort((a, b) => a.gap - b.gap)[0];
  const step = trial.choices.some(v => v.weight === 1.5) ? 0.5 : 1;
  const start = Math.max(save ? step : 0, closest.gap - (offset % 3) * step);
  const answers = [start, start + step, start + 2 * step];
  return { save, possible: 0, total: moves.length, options: [], closest: { ...closest, seat, answers } };
}
