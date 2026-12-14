import { useEffect, useRef, useState } from "react";
import { Player, Turn } from "./model";
import { describe, phaseText } from "./narration";

function Ballots({ events, players }: { events: Turn[]; players: Player[] }) {
  const rounds = new Map<string, Map<number, Turn[]>>();
  for (const e of events) {
    if (e.kind !== "vote" || !e.target) continue;
    const key = "第 " + e.day + " 天　" + e.text;
    if (!rounds.has(key)) rounds.set(key, new Map());
    const targets = rounds.get(key)!;
    targets.set(e.target, [...(targets.get(e.target) || []), e]);
  }
  if (!rounds.size) return <p className="hint">还没有人投票。</p>;
  const total = (votes: Turn[]) => votes.reduce((sum, e) => sum + (e.weight || 1), 0);
  return (
    <>
      {Array.from(rounds).map(([title, targets]) => (
        <section className="ballots" key={title}>
          <h3>{title}</h3>
          {Array.from(targets)
            .sort((a, b) => total(b[1]) - total(a[1]))
            .map(([seat, votes]) => (
              <div key={seat}>
                <strong>
                  {seat} 号 {players[seat - 1].name}
                </strong>
                <b>{total(votes)} 票</b>
                <div className="voters">
                  {votes.map((v) => (
                    <span key={v.seq}>
                      {v.actor} 号{v.weight === 1.5 ? "（警长）" : ""}
                    </span>
                  ))}
                </div>
              </div>
            ))}
        </section>
      ))}
    </>
  );
}

export function Journal({
  visible,
  players,
  human,
  finished,
  paused,
  prompt,
}: {
  visible: Turn[];
  players: Player[];
  human: number | null;
  finished: boolean;
  paused: boolean;
  prompt: boolean;
}) {
  const [votesOnly, filter] = useState(false);
  const log = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    if (log.current && follow.current) log.current.scrollTop = log.current.scrollHeight;
  }, [visible.length, votesOnly]);
  const toggle = (votes: boolean) => {
    follow.current = true;
    filter(votes);
  };
  return (
    <aside className="journal">
      <div className="logTabs">
        <button aria-pressed={!votesOnly} onClick={() => toggle(false)}>
          记事
        </button>
        <button aria-pressed={votesOnly} onClick={() => toggle(true)}>
          票型
        </button>
        <span>{finished ? "终局" : prompt ? "轮到你了" : paused ? "已暂停" : "进行中"}</span>
      </div>
      <div
        ref={log}
        className="logBody"
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 42;
        }}
      >
        {votesOnly ? (
          <Ballots events={visible} players={players} />
        ) : (
          visible.map((e) => (
            <div key={e.seq} className={"line " + e.kind + (e.private ? " personal" : "")}>
              {e.kind === "speech" ? (
                <>
                  <b>
                    {e.actor} 号 {players[e.actor! - 1].name}
                    <small>{phaseText[e.phase]}</small>
                  </b>
                  <p>{e.text}</p>
                </>
              ) : (
                <>
                  {e.kind === "vote" && (
                    <small>
                      第 {e.day} 天 · {e.text}
                      {e.weight === 1.5 ? " · 警长 1.5 票" : ""}
                    </small>
                  )}
                  {e.private && human && <small>仅自己可见</small>}
                  {describe(e, players)}
                </>
              )}
            </div>
          ))
        )}
      </div>
    </aside>
  );
}
