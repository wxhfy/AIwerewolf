import { useState } from "react";
import type { voteTrial } from "./ballotReplay";

type Trial = NonNullable<ReturnType<typeof voteTrial>>;

export function VoteTrial({ trial, human }: { trial: Trial; human: number | null }) {
  const { choices, original } = trial;
  const [voter, setVoter] = useState(choices.find((v) => v.actor === human)?.actor ?? choices[0].actor!);
  const [target, setTarget] = useState(0);
  const vote = choices.find((v) => v.actor === voter)!;
  const changed = target ? trial.calculate(voter, target) : null;
  return (
    <details
      className="voteTrial"
      onToggle={(e) => {
        if (e.currentTarget.open) e.currentTarget.scrollIntoView({ block: "nearest" });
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
      <small>只重算这一轮，其他人的票和存档不变。</small>
    </details>
  );
}
