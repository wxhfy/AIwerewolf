import { useEffect, useRef, useState } from "react";
import { compareBranches, type BranchPair } from "@/components/table/transport";
import { TableError } from "./errors";
import type { Player, Turn } from "./model";
import { describe, isNight } from "./narration";

export type ReplaySource = { id: string; winner: BranchPair["control"]["winner"] };

const camp = (winner: string) => winner === "wolf" ? "狼队胜" : "好人胜";

function moment(events: Turn[]) {
  return "第 " + events.at(-1)!.day + (isNight(events) ? " 夜" : " 天");
}

function publicLine(event: Turn, players: Player[]) {
  const text = describe(event, players);
  return event.kind === "speech" ? event.actor + " 号说「" + text + "」" : text;
}

// Compare what a reader can see. Two hidden actions may lead to identical public records.
function firstChange(pair: BranchPair, players: Player[]) {
  const left = pair.control.events;
  const right = pair.changed.events;
  const i = left.findIndex((a, index) => {
    const b = right[index];
    return !b || a.day !== b.day || a.kind !== b.kind || a.phase !== b.phase ||
      a.actor !== b.actor || a.target !== b.target || a.text !== b.text || a.weight !== b.weight;
  });
  if (i < 0) return <p>这一票之后，两条路线的公开经过相同。</p>;
  return (
    <div className="firstChange">
      <strong>最早的不同 · {moment(left.slice(0, i + 1))}</strong>
      <p>原投 · {publicLine(left[i], players)}</p>
      <p>改投 · {publicLine(right[i], players)}</p>
    </div>
  );
}

export function BranchReview({ source, vote, target, players }: {
  source: ReplaySource;
  vote: Turn;
  target: number;
  players: Player[];
}) {
  const [pair, setPair] = useState<BranchPair>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [path, choose] = useState<keyof BranchPair>("changed");

  const result = useRef<HTMLElement>(null);

  useEffect(() => {
    if (pair) result.current?.scrollIntoView({ block: "nearest" });
  }, [pair]);

  async function run() {
    setPending(true);
    setError("");
    try {
      setPair(await compareBranches(source.id, vote.seq, target));
    } catch (e) {
      setError(e instanceof TableError ? e.message : "推演中断，请重试。");
    } finally {
      setPending(false);
    }
  }

  if (!pair) return (
    <section className="branchReview">
      <button className="runBranch" onClick={run} disabled={pending}>
        {pending ? "推演中…" : error ? "重新推演" : "推演到终局"}
      </button>
      {error && <p role="alert">{error}</p>}
    </section>
  );

  const events = pair[path].events;
  return (
    <section ref={result} className="branchReview" aria-label="终局推演">
      <p role="status">实战 · {camp(source.winner)}{"　"}推演 · {pair.control.winner === pair.changed.winner ? "胜方不变" : "胜负逆转"}</p>
      <div className="branchPaths">
        {(["control", "changed"] as const).map((key) => (
          <button key={key} aria-pressed={path === key} onClick={() => choose(key)}>
            {key === "control" ? "原投" : "改投"} {key === "control" ? vote.target : target} 号
            <strong>{camp(pair[key].winner)}</strong>
            {moment(pair[key].events)}
          </button>
        ))}
      </div>
      <p>{describe(events.at(-1)!, players)}</p>
      {firstChange(pair, players)}
      <small>投票后，所有座位由本地策略接手。保留原票也可能走出不同结局。</small>
      <details key={path} className="branchLog">
        <summary>查看{path === "control" ? "原投" : "改投"}后的公开经过</summary>
        <ol>
          {events.map((event) => (
            <li key={event.seq} data-kind={event.kind}>
              {event.kind === "speech" && <strong>{event.actor} 号 · </strong>}
              {describe(event, players)}
            </li>
          ))}
        </ol>
      </details>
    </section>
  );
}
