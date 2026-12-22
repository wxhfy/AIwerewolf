import { memo, useEffect, useRef, useState } from "react";
import { publicReports } from "./publicReports";
import { Modal } from "./Shell";
import { Player, roles, Turn, wolf } from "./model";
import { ballotRounds, describe, phaseText, total } from "./narration";
import { voteTrial } from "./ballotReplay";
import { VoteTrial } from "./VoteTrial";
import type { ReplaySource } from "./BranchReview";

type BallotProps = {
  source?: ReplaySource;
  rounds: ReturnType<typeof ballotRounds>;
  players: Player[];
  revisit?: (seq: number) => void;
};

function Ballots({ rounds, players, revisit, human, completed, source }: BallotProps & {
  human: number | null;
  completed?: Turn[];
}) {
  if (!rounds.length) return <p className="hint">还没有人投票。</p>;
  return (
    <>
      {rounds.map((round, index) => {
        const { title, targets, last, proof } = round;
        const trial = completed && voteTrial(round, rounds[index - 1], players, completed);
        return (
          <section className="ballots" key={title}>
            <h3>
              {title}
              {revisit && (
                <button className="revisit" onClick={() => revisit(last)}>
                  回看计票
                </button>
              )}
            </h3>
            {proof && (
              <p className="pledgeProof" data-changed={proof.vote.target !== proof.reply.pledge}>
                {proof.reply.actor} 号报票 {proof.reply.pledge} 号 ·{" "}
                {proof.vote.target === proof.reply.pledge ? "如约投出" : `改投 ${proof.vote.target} 号`}
                {revisit && (
                  <button className="revisit" onClick={() => revisit(proof.reply.seq)}>
                    听原话
                  </button>
                )}
              </p>
            )}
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
            {trial && <VoteTrial trial={trial} human={human} source={source} players={players} />}
          </section>
        );
      })}
    </>
  );
}

// 将整个座号当作一个词，不能把 12 号算成 2 号。单纯提及不等于指控。
const seatNumber = /([0-9０-９]+\s*号)/u;

function namesSeat(part: string, seat: number) {
  return part.endsWith("号") && parseInt(part.normalize("NFKC")) === seat;
}

function ReportBook({ visible, seats, revealed, human, revisit }: {
  visible: Turn[];
  seats: number;
  revealed?: Player[];
  human: number | null;
  revisit?: (seq: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const reports = publicReports(visible, seats);
  if (!reports.length) return null;
  // A completed replay may already contain every role while its cursor is still on day one.
  const verdict = revealed && visible.at(-1)?.kind === "end" ? revealed : undefined;
  return (
    <>
      <button type="button" className="reportOpen" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        公开报验簿 · {reports.length} 条
      </button>
      {open && (
        <Modal title="公开报验簿" close={() => setOpen(false)}>
          <div className="reportBook">
            <p>{verdict ? "亮牌核对 · 报对也可能是悍跳。点开看原话和投票。" : "只记桌上听到的说法，真假由你判断。点开看原话。"}</p>
            {reports.map(r => {
              const speaker = verdict?.find(p => p.seat === r.actor)?.role;
              const target = verdict?.find(p => p.seat === r.target)?.role;
              const ballots = verdict ? visible.filter(e =>
                e.day === r.day && e.seq > r.seq && e.kind === "vote" && e.private === false &&
                e.phase === "DAY_VOTE" && e.text === "放逐"
              ) : [];
              const mine = human && ballots.find(e => e.actor === human)?.target;
              return (
                <details key={r.seq}>
                  <summary>
                    第 {r.day} 天 · {r.actor} 号报 {r.target} 号<b data-red={r.claim === "查杀"}>{r.claim}</b>
                    {r.notes.length > 0 && <small>{r.notes.join(" · ")}</small>}
                    {speaker && target && roles[speaker] && roles[target] && (
                      <small className="reportResult">
                        {r.actor} 号是{roles[speaker][0]}，{r.target} 号是{roles[target][0]}。
                        <span>{wolf(target) === (r.claim === "查杀") ? "报验相符" : "报验不符"}</span>
                      </small>
                    )}
                  </summary>
                  <blockquote>{r.text}</blockquote>
                  {ballots.length > 0 && (
                    <p>首轮有 {ballots.filter(e => e.target === r.target).length} 人投了 {r.target} 号{mine ? `，你投了 ${mine} 号` : ""}。</p>
                  )}
                  {verdict && revisit && (
                    <button className="lineBtn" onClick={() => { setOpen(false); revisit(r.seq); }}>回听这句</button>
                  )}
                </details>
              );
            })}
          </div>
        </Modal>
      )}
    </>
  );
}

type Tab = "记事" | "票型" | "笔记";
export type Mark = "疑狼" | "偏好人";
export type Marks = Partial<Record<number, Mark>>;

export const Journal = memo(function Journal({
  source,
  marks,
  mark,
  rounds,
  revisit,
  visible,
  players,
  human,
  finished,
  paused,
  prompt,
}: BallotProps & {
  marks: Marks;
  mark?: (seat: number, value: Mark) => void;
  visible: Turn[];
  human: number | null;
  finished: boolean;
  paused: boolean;
  prompt: boolean;
}) {
  const [tab, filter] = useState<Tab>("记事");
  const [seat, choose] = useState(human === 1 ? 2 : 1);
  const notebook = tab === "笔记";
  const canMark =
    mark &&
    !players[seat - 1].known &&
    !visible.some((e) => e.target === seat && (e.kind === "check" || e.kind === "reveal"));
  const lines = notebook
    ? visible.filter(
        (e) =>
          e.actor === seat ||
          e.target === seat ||
          e.addressed === seat ||
          (e.kind === "speech" && e.text.split(seatNumber).some((part) => namesSeat(part, seat))),
      )
    : visible;
  const log = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const cursor = visible.at(-1)?.seq;
  useEffect(() => {
    if (log.current && follow.current) log.current.scrollTop = log.current.scrollHeight;
  }, [lines.length, tab, seat, cursor]);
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
          {canMark &&
            (["疑狼", "偏好人"] as const).map((value) => (
              <button key={value} aria-pressed={marks[seat] === value} onClick={() => mark(seat, value)}>
                {value}
              </button>
            ))}
          {players[seat - 1].style && (
            <p className="habit">
              <b>{players[seat - 1].style}</b> · {players[seat - 1].habit}
            </p>
          )}
          <ReportBook visible={visible} seats={players.length} revealed={finished ? players : undefined} human={human} revisit={revisit} />
          <small>{canMark ? "标记仅自己可见，再点一次取消。" : "按时间查阅发言、他人点名和票型。"}</small>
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
          <Ballots source={source} rounds={rounds} players={players} revisit={revisit} human={human} completed={finished ? visible : undefined} />
        ) : !lines.length ? (
          <p className="hint">此人还没有留下记录。</p>
        ) : (
          lines.map((e, i) => (
            <JournalLine
              key={e.seq}
              e={e}
              firstVote={e.kind === "vote" && (lines[i - 1]?.kind !== "vote" || lines[i - 1].text !== e.text)}
              players={players}
              human={human}
              seat={notebook ? seat : undefined}
              revisit={notebook || e.reference ? revisit : undefined}
              source={e.reference ? visible.find((item) => item.seq === e.reference && !item.private) : undefined}
            />
          ))
        )}
      </div>
    </aside>
  );
});

const JournalLine = memo(function JournalLine({
  e,
  firstVote,
  players,
  human,
  seat,
  revisit,
  source,
}: {
  e: Turn;
  source?: Turn;
  firstVote: boolean;
  players: Player[];
  human: number | null;
  seat?: number;
  revisit?: (seq: number) => void;
}) {
  return (
    <div className={"line " + e.kind + (firstVote ? " firstVote" : "") + (e.private ? " personal" : "")}>
      {e.kind === "speech" || e.kind === "whisper" ? (
        <>
          <b>
            {e.actor} 号 {players[e.actor! - 1].name}
            <small>
              {seat && "第 " + e.day + (e.kind === "whisper" ? " 夜 · " : " 天 · ")}
              {e.kind === "whisper"
                ? "狼队密议"
                : e.hearing
                  ? { question: "票前对质", cite: "引用原话", reply: "回应对质" }[e.hearing]
                  : e.addressed
                    ? `问 ${e.addressed} 号`
                    : e.retort
                      ? "回应追问"
                      : e.pledge
                        ? `当面报票 · ${e.pledge} 号`
                        : phaseText[e.phase]}
            </small>
          </b>
          <p>
            {seat
              ? e.text
                  .split(seatNumber)
                  .map((part, i) => (namesSeat(part, seat) ? <mark key={i}>{part}</mark> : part))
              : e.text}
          </p>
          {source && (
            <p className="quotedLine">
              {source.actor} 号 <q>{source.text}</q>
              {revisit && (
                <button className="revisit" onClick={() => revisit(source.seq)}>听原话</button>
              )}
            </p>
          )}
        </>
      ) : (
        <>
          {e.kind === "vote" && (
            <small>
              第 {e.day} 天 · {e.text}
              {e.weight === 1.5 ? " · 警长 1.5 票" : ""}
            </small>
          )}
          {seat && e.kind !== "vote" && (
            <small>
              第 {e.day} {e.phase.startsWith("NIGHT") ? "夜" : "天"}
            </small>
          )}
          {e.private && human && (
            <small>{e.phase === "NIGHT_WOLF_ACTION" ? "仅狼队可见" : "仅自己可见"}</small>
          )}
          {describe(e, players)}
        </>
      )}
      {revisit && (
        <button className="revisit" onClick={() => revisit(e.seq)}>
          回到此处
        </button>
      )}
    </div>
  );
});
