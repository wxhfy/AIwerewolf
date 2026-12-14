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

type Tab = "记事" | "票型" | "笔记";
export type Mark = "疑狼" | "偏好人";
export type Marks = Partial<Record<number, Mark>>;

export function Journal({
  marks,
  mark,
  visible,
  players,
  human,
  finished,
  paused,
  prompt,
}: {
  marks: Marks;
  mark?: (seat: number, value: Mark) => void;
  visible: Turn[];
  players: Player[];
  human: number | null;
  finished: boolean;
  paused: boolean;
  prompt: boolean;
}) {
  const [tab, filter] = useState<Tab>("记事");
  const [seat, choose] = useState(human === 1 ? 2 : 1);
  const notebook = tab === "笔记";
  const lines = notebook ? visible.filter((e) => e.actor === seat || e.target === seat) : visible;
  const log = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useEffect(() => {
    if (log.current && follow.current) log.current.scrollTop = log.current.scrollHeight;
  }, [lines.length, tab, seat]);
  const toggle = (votes: Tab) => {
    follow.current = true;
    filter(votes);
  };
  return (
    <aside className="journal">
      <div className="logTabs">
        {(["记事", "票型", "笔记"] as const).map((name) => (
          <button key={name} aria-pressed={tab === name} onClick={() => toggle(name)}>
            {name}
          </button>
        ))}
        <span>{finished ? "终局" : prompt ? "轮到你了" : paused ? "已暂停" : "进行中"}</span>
      </div>
      {notebook && (
        <div className="paperNotes">
          <select
            value={seat}
            aria-label="查阅座位"
            onChange={(e) => {
              follow.current = true;
              choose(Number(e.target.value));
            }}
          >
            {players.map((p) => (
              <option value={p.seat} key={p.seat}>
                {p.seat} 号 {p.name}
              </option>
            ))}
          </select>
          {mark &&
            !players[seat - 1].known &&
            (["疑狼", "偏好人"] as const).map((value) => (
              <button key={value} aria-pressed={marks[seat] === value} onClick={() => mark(seat, value)}>
                {value}
              </button>
            ))}
          <small>
            {mark && !players[seat - 1].known
              ? "仅自己可见，再点一次取消标记。"
              : "按时间查阅该席位的行动和得票。"}
          </small>
        </div>
      )}
      <div
        ref={log}
        className="logBody"
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 42;
        }}
      >
        {tab === "票型" ? (
          <Ballots events={visible} players={players} />
        ) : !lines.length ? (
          <p className="hint">此人还没有留下记录。</p>
        ) : (
          lines.map((e) => (
            <div key={e.seq} className={"line " + e.kind + (e.private ? " personal" : "")}>
              {e.kind === "speech" ? (
                <>
                  <b>
                    {e.actor} 号 {players[e.actor! - 1].name}
                    <small>
                      {notebook && "第 " + e.day + " 天 · "}
                      {phaseText[e.phase]}
                    </small>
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
