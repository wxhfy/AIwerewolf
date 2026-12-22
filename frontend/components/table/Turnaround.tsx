import { useEffect, useRef } from "react";
import { actionName, camp, impact, roundName } from "./branchImpact";
import { roles, type Player } from "./model";
import type { Alternative, Branch, ReplayChoice } from "./transport";

// Keep just the first public difference for review, not a second full event log for every guess.
export function scorePuzzle(branch: Branch, players: Player[], choice: ReplayChoice, guess: string, items: Alternative[]) {
  const answers = items.map(item => ({
    option: item.option, winner: item.winner, first: impact(branch, item, players)[0],
  }));
  const flips = answers.filter(a => a.winner !== branch.winner);
  const right = guess === "none" ? !flips.length : flips.some(a => a.option === guess);
  const attack = branch.attacks?.[choice.day];
  const locked = attack && choice.base.startsWith("attack:") && items.every(a => a.attacks?.[choice.day] === attack);
  return { answers, guess, right, locked, flips: flips.length };
}

export type Solved = ReturnType<typeof scorePuzzle>;

export function Turnaround({ choice, solved, answered, total, correct, branch, players, pending, pick, next, back }: {
  choice: ReplayChoice;
  solved?: Solved;
  answered: number;
  total: number;
  correct: number;
  branch: Branch;
  players: Player[];
  pending: boolean;
  pick: (option: string) => void;
  next?: () => void;
  back: () => void;
}) {
  const { answers, guess, right, locked, flips } = solved ?? {};
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: "nearest" });
  }, [choice, answers]);
  const role = roles[players[choice.seat - 1].role!][0];
  const attack = branch.attacks?.[choice.day];
  const otherVotes = branch.events.filter(e => e.kind === "vote" && e.day === choice.day &&
    e.text === (choice.round === "pk" ? "加赛" : "放逐") && e.actor !== choice.seat && !e.private);
  const otherWolves = branch.night_choices?.filter(move => move.day === choice.day &&
    move.seat !== choice.seat && move.base.startsWith("attack:")) ?? [];
  const options = choice.options.filter(o => o !== choice.base);
  return (
    <section ref={ref} tabIndex={-1} className="turnaround" aria-label="换边挑战">
      <div className="between"><strong>换边挑战</strong><span>改动前 · {camp(branch.winner)}</span></div>
      <small aria-label="本路线挑战进度">已答 {answered} / {total} · 猜对 {correct} · 每题只计首次</small>
      <h3>{roundName(choice)} · {choice.seat} 号{role}</h3>
      <p>原定{actionName(choice.base)}。只换这一手，哪种走法能让{branch.winner === "wolf" ? "好人" : "狼队"}翻盘？</p>
      {choice.base.startsWith("attack:") && <small>你只能改自己的提议，夜袭目标由狼队合票决定。</small>}
      {choice.round !== "night" && choice.weight === 1.5 && <small>你有警徽，这一票抵 1.5 票。</small>}
      <details key={choice.day + choice.round + choice.seat}>
        <summary>看一条线索</summary>
        {choice.round === "night" ? (
          <>
            {choice.base.startsWith("attack:") && otherWolves.length > 0 && (
              <p>{otherWolves.map(c => c.seat + " 号" + actionName(c.base)).join("，")}。</p>
            )}
            <p>这一夜原本{attack ? "合票夜袭 " + attack + " 号" : "没有夜袭目标"}。{roles[players[choice.seat - 1].role!][1]}</p>
          </>
        ) : (
          <p>其余明票 · {otherVotes.map(e => e.actor + " 号" + (e.weight === 1.5 ? "♛" : "") + " → " + e.target + " 号").join("，") || "无"}</p>
        )}
      </details>
      {answers && (
        <output data-right={right}>
          <strong>{right ? "猜对了" : "没猜中"}</strong>
          {flips ? `共 ${flips} 种走法能翻盘。` : "换遍这一席的合法走法，胜方都不变。"}
          <small>{locked ? `改了提议，合票目标仍是 ${attack} 号。` : "点一手接着演，或换个位置再试。"}</small>
        </output>
      )}
      <div className="turnMoves" aria-busy={pending}>
        {options.map(o => {
          const result = answers?.find(a => a.option === o);
          const first = result?.first;
          return (
            <button key={o} type="button" onClick={() => pick(o)} disabled={pending}
              data-move={o} aria-pressed={guess === o} data-flip={result && result.winner !== branch.winner}>
              <strong>{actionName(o)}</strong>
              {result && <span>{camp(result.winner)} ›</span>}
              {first && <small>{first.key} · {first.before} → {first.after}</small>}
            </button>
          );
        })}
        {(!answers || guess === "none") && (
          <button type="button" onClick={() => pick("none")} disabled={pending || !!answers}
            aria-pressed={guess === "none"}>都不能翻盘</button>
        )}
      </div>
      {pending && <p role="status">推演中…</p>}
      <div className="between">
        <button type="button" className="compareStep" onClick={back}>回到推演</button>
        {next && <button type="button" className="compareStep" disabled={pending} onClick={next}>换一席</button>}
      </div>
    </section>
  );
}
