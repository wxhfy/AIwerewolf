import { useEffect, useRef, useState } from "react";
import { BranchReview, type ReplaySource } from "./BranchReview";
import type { Player } from "./model";
import { votePuzzle, type voteTrial } from "./ballotReplay";

type Trial = NonNullable<ReturnType<typeof voteTrial>>;

function KeyVote({ trial, players, useMove }: {
  trial: Trial;
  players: Player[];
  useMove: (actor: number, target: number) => void;
}) {
  const [answer, guess] = useState<number>();
  const [puzzle] = useState(() => votePuzzle(trial, players));
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    if (answer !== undefined) box.current?.scrollIntoView({ block: "nearest" });
  }, [answer]);
  if (!puzzle) return null;
  const { save, options, possible, total, closest } = puzzle;
  const picked = answer === undefined ? undefined : options[answer];
  const example = closest?.move ?? options.find(m => m.works)!;
  const label = (m: typeof example) => `${m.voter} 号${m.weight === 1.5 ? "（警长）" : ""}改投 ${m.target} 号`;
  const question = closest
    ? save ? `只改一张狼票，${save} 号领先第二名的票差最小能缩到多少？`
      : `只改一张好人票，${closest.seat} 号狼和最高票的差距最小能缩到多少？`
    : save ? `只改一张狼票，哪一手能让 ${save} 号避开本轮直接放逐？`
      : "只改一张好人票，哪一手能直接放逐一只狼？";
  const labels = closest ? closest.answers.map(n => n ? n + " 票" : "平票") : options.map(label);
  if (labels.length === 1) labels.push("这一票也不行");
  const totals = [...trial.original.tally].sort((a, b) => b[1] - a[1]).map(([s, n]) => `${s} 号 ${n} 票`);
  if (closest && !trial.original.tally.has(closest.seat)) totals.push(`${closest.seat} 号 0 票`);
  const correct = closest ? closest.answers.indexOf(closest.gap) : options.indexOf(example);
  return (
    <section className="keyVote" role="group" aria-label="找出关键票" ref={box}>
      {answer === undefined ? (
        <button type="button" onClick={() => guess(-1)}>找出关键票</button>
      ) : (
        <>
          <small>原票型 · {totals.join(" · ")}</small>
          <p>{question}</p>
          {answer < 0 ? (
            <div>
              {labels.map((text, i) => (
                <button type="button" key={i} onClick={() => guess(i)}>{text}</button>
              ))}
            </div>
          ) : (
            <div aria-live="polite">
              <p><strong>{answer === correct ? "猜对了" : "再算一遍"} · {labels[correct]}</strong></p>
              {picked && picked !== example && <p>{label(picked)}，{picked.result}。</p>}
              <p>{example.voter} 号{example.weight === 1.5 ? "（警长）" : ""}原投 {example.from} 号，改投 {example.target} 号后，{example.result}。</p>
              {closest && <p>{closest.seat} 号得 {closest.votes} 票，其余人最高 {closest.other} 票。</p>}
              <p>{total} 种合法改法中，{closest ? "这是最小票差" : `${possible} 种能做到`}。</p>
              <button type="button" onClick={() => useMove(example.voter, example.target)}>试这张票</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export function VoteTrial({ trial, human, source, players }: {
  trial: Trial;
  human: number | null;
  source?: ReplaySource;
  players: Player[];
}) {
  const { choices, original } = trial;
  const [opened, open] = useState(false);
  const [voter, setVoter] = useState(choices.find((v) => v.actor === human)?.actor ?? choices[0].actor!);
  const [target, setTarget] = useState(0);
  const vote = choices.find((v) => v.actor === voter)!;
  const changed = target ? trial.calculate(voter, target) : null;
  return (
    <details
      className="voteTrial"
      onToggle={(e) => {
        if (e.currentTarget.open) {
          open(true);
          e.currentTarget.scrollIntoView({ block: "nearest" });
        }
      }}
    >
      <summary>改一票试试</summary>
      <p>原局 · {original.result}</p>
      <div>
        <select
          aria-label="投票人"
          value={voter}
          onChange={(e) => {
            setVoter(Number(e.target.value));
            setTarget(0);
          }}
        >
          {choices.map((v) => (
            <option key={v.actor} value={v.actor!}>
              {v.actor} 号{v.actor === human ? "（你）" : ""}{v.weight === 1.5 ? " · 警长" : ""}
            </option>
          ))}
        </select>
        <span>改投</span>
        <select aria-label="改投对象" value={target || ""} onChange={(e) => setTarget(Number(e.target.value))}>
          <option value="">选座号</option>
          {trial.alternatives(vote).map((seat) => <option key={seat} value={seat}>{seat} 号</option>)}
        </select>
      </div>
      <output>
        {changed ? (
          <>
            {[vote.target!, target].map((s) => (
              <span key={s}>{s} 号从 {original.tally.get(s) ?? 0} 票变为 {changed.tally.get(s) ?? 0} 票</span>
            ))}
            <strong>试算 · {changed.result}</strong>
          </>
        ) : <span>{voter} 号原投 {vote.target} 号，票权 {vote.weight}。</span>}
      </output>
      <small>本轮只改这一票，原局存档不变。</small>
      {opened && !target && (
        <KeyVote trial={trial} players={players} useMove={(actor, to) => {
          setVoter(actor);
          setTarget(to);
        }} />
      )}
      {source && target > 0 && (
        <BranchReview key={source.id + ":" + vote.seq + ":" + target} source={source} vote={vote} target={target} players={players} />
      )}
    </details>
  );
}
