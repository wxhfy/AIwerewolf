import { useEffect, useRef, useState } from "react";
import {
  compareBranches, type Alternative, type Branch, type BranchPair, type ReplayChoice, type ReplayEdit, type ReplayPoint,
} from "@/components/table/transport";
import { actionName, camp, choicesAfter, impact, roundName } from "./branchImpact";
import { scorePuzzle, Turnaround, type Solved } from "./Turnaround";
import { TableError } from "./errors";
import { roles, wolf, type Player, type Turn } from "./model";
import { Modal } from "./Shell";
import { describe, isNight } from "./narration";

export type ReplaySource = { id: string; winner: BranchPair["control"]["winner"] };

function moment(events: Turn[]) {
  return "第 " + events.at(-1)!.day + (isNight(events) ? " 夜" : " 天");
}

function publicLine(event: Turn, players: Player[]) {
  const text = describe(event, players);
  return event.kind === "speech" ? event.actor + " 号说「" + text + "」" : text;
}

// Compare what a reader can see. Two hidden actions may lead to identical public records.
function firstChange(pair: BranchPair, players: Player[], before = "原投", after = "改投") {
  const left = pair.control.events;
  const right = pair.changed.events;
  const i = left.findIndex((a, index) => {
    const b = right[index];
    return !b || a.day !== b.day || a.kind !== b.kind || a.phase !== b.phase ||
      a.actor !== b.actor || a.target !== b.target || a.text !== b.text || a.weight !== b.weight;
  });
  if (i < 0) return <p>两条路线的公开经过相同。</p>;
  return (
    <div className="firstChange">
      <strong>最早的不同 · {moment(left.slice(0, i + 1))}</strong>
      <p>{before} · {publicLine(left[i], players)}</p>
      <p>{after} · {publicLine(right[i], players)}</p>
    </div>
  );
}

function BranchLog({ players, events, label }: { players: Player[]; events: Turn[]; label: string }) {
  return (
    <details className="branchLog">
      <summary>查看{label}后的公开经过</summary>
      <ol>
        {events.map((event) => (
          <li key={event.seq} data-kind={event.kind}>
            {event.kind === "speech" && <strong>{event.actor} 号 · </strong>}
            {describe(event, players)}
          </li>
        ))}
      </ol>
    </details>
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
      {events.some((e) => e.kind === "night" || e.kind === "vote") && (
        <StepReplay key={path} id={source.id} vote={vote} target={target} players={players} path={path} />
      )}
      <BranchLog key={"log-" + path} players={players} events={events} label={path === "control" ? "原投" : "改投"} />
    </section>
  );
}

type ReplayState = {
  edits: ReplayEdit[];
  branch: Branch;
  choices: ReplayChoice[];
  solved?: Map<ReplayChoice, Solved>;
  comparison?: { index: number; alternatives: Alternative[] };
};

function Alternatives({ branch, players, choice, items, play, pending }: {
  branch: Branch;
  choice: ReplayChoice;
  players: Player[];
  items: Alternative[];
  play: (option: string) => void;
  pending: boolean;
}) {
  const flips = items.filter(item => item.winner !== branch.winner).length;
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: "nearest" });
  }, []);
  return (
    <section ref={ref} tabIndex={-1} className="replayVariants" aria-label="这一步的其他走法">
      <p>原定{actionName(choice.base)}，{moment(branch.events)}{camp(branch.winner)}。</p>
      <p>另有 {items.length} 种走法，其中 {flips} 种改变胜方。</p>
      <small>固定此前所有选择，只换这一手。点任一行接着推演。</small>
      {items.map(item => {
        const first = impact(branch, item, players)[0];
        return (
          <button
            type="button" key={item.option} disabled={pending}
            data-flip={item.winner !== branch.winner}
            onClick={() => play(item.option)}
          >
            <strong>{actionName(item.option)}</strong>
            <span>{moment(item.events)} · {camp(item.winner)} ›</span>
            {first && <small>{first.key}{"　"}{first.before} → {first.after}</small>}
          </button>
        );
      })}
    </section>
  );
}

function StepReplay({ id, vote, target, path, players }: {
  id: string;
  vote: Turn;
  target: number;
  path: keyof BranchPair;
  players: Player[];
}) {
  // 每步都是从原局开始的只读重放。撤回仅移除本地结果，不回写行动。
  const [puzzle, setPuzzle] = useState<ReplayChoice>();
  const challenge = useRef<HTMLButtonElement>(null);
  const [history, setHistory] = useState<ReplayState[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [index, select] = useState(0);
  const [option, change] = useState("");
  const opener = useRef<HTMLButtonElement>(null);
  const generation = useRef(0);
  const latest = history.at(-1);
  const initial = history[0]?.branch;
  const changesList = useRef<HTMLOListElement>(null);

  useEffect(() => {
    changesList.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [history.length]);

  function reset(nextIndex = 0) {
    setPuzzle(undefined);
    select(nextIndex);
    change("");
    setError("");
  }

  async function simulate(edits: ReplayEdit[], explore?: ReplayPoint, guess?: string) {
    const ticket = ++generation.current;
    setPending(true);
    setError("");
    try {
      const branch = (await compareBranches(id, vote.seq, target, { path, edits, explore }))[path];
      if (ticket !== generation.current) return;
      if (explore && latest) {
        const alternatives = branch.alternatives;
        if (!alternatives?.length) throw new Error("Missing alternatives");
        if (puzzle && guess) {
          const solved = new Map(latest.solved);
          solved.set(puzzle, scorePuzzle(latest.branch, players, puzzle, guess, alternatives));
          setHistory([...history.slice(0, -1), { ...latest, solved }]);
        } else {
          setHistory([...history.slice(0, -1), { ...latest, comparison: { index, alternatives } }]);
        }
        return;
      }
      const choices = choicesAfter(branch, edits.at(-1));
      setHistory([...history, { edits, branch, choices }]);
      reset();
    } catch (e) {
      if (ticket === generation.current) setError(e instanceof TableError ? e.message : "暂时无法接手，请稍后重试。");
    } finally {
      if (ticket === generation.current) setPending(false);
    }
  }

  function close() {
    // 服务端可能仍在计算。忽略晚到的响应，避免用户关闭后又自动打开。
    generation.current++;
    setPending(false);
    reset();
    setHistory([]);
    requestAnimationFrame(() => opener.current?.focus({ preventScroll: true }));
  }

  if (!latest) return (
    <>
      <button ref={opener} type="button" className="runBranch nightOpen" onClick={() => simulate([])} disabled={pending}>
        {pending ? "正在复盘…" : "接手推演"}
      </button>
      {error && <p role="alert">{error}</p>}
    </>
  );

  const { edits, branch, choices } = latest;
  const losing = choices.filter(c => players[c.seat - 1]?.role && c.options.length > 1 &&
    wolf(players[c.seat - 1].role) !== (branch.winner === "wolf"));
  const choice = puzzle ?? choices[index];
  const solved = puzzle && latest.solved?.get(puzzle);
  const point = choice && { day: choice.day, round: choice.round, seat: choice.seat };
  const play = (action: string) => simulate([...edits, { ...point, option: action }]);
  const alternatives = latest.comparison?.index === index ? latest.comparison.alternatives : undefined;
  const who = (seat: number) => seat + " 号 " + roles[players[seat - 1].role!][0];

  if (puzzle) return (
    <Modal title="接手推演" close={close}>
      <div className="nightReplay">
        <Turnaround choice={puzzle} solved={solved} branch={branch} players={players} pending={pending}
          answered={latest.solved?.size ?? 0} total={losing.length}
          correct={Array.from(latest.solved?.values() ?? []).filter(item => item.right).length}
          pick={move => solved ? play(move) : simulate(edits, point, move)}
          next={losing.length > 1 ? () => {
            setError("");
            setPuzzle(losing[(losing.indexOf(choice) + 1) % losing.length]);
          } : undefined}
          back={() => {
            generation.current++;
            setPending(false);
            setPuzzle(undefined);
            setError("");
            requestAnimationFrame(() => challenge.current?.focus());
          }}
        />
        {error && <p role="alert">{error}</p>}
      </div>
    </Modal>
  );

  return (
    <Modal title="接手推演" close={close}>
      <div className="nightReplay">
        <p>第 {vote.day} 天 · {vote.actor} 号{path === "control" ? "原投 " + vote.target : "改投 " + target} 号</p>
        <p>夜间、放逐、加赛各可改一手。其余由本地策略接手，关闭后不留改动。</p>
        {!!edits.length && (
          <>
            <div role="status" className="nightOutcome">
              <span>自动 · {moment(initial.events)} · {camp(initial.winner)}</span>
              <span>接手 · {moment(branch.events)} · {camp(branch.winner)}</span>
              <strong>{branch.winner === initial.winner ? "胜方不变" : "胜负逆转"}</strong>
            </div>
            <ol ref={changesList} className="nightSteps">
              {edits.map((edit, i) => {
                const prior = history[i];
                const after = history[i + 1].branch;
                const move = prior.choices.find(c => c.day === edit.day && c.round === edit.round && c.seat === edit.seat)!;
                const changes = impact(prior.branch, after, players);
                return (
                  <li key={i}>
                    <details open={i === edits.length - 1}>
                      <summary>
                        {roundName(edit)} · {who(edit.seat)}
                        <span>{actionName(move.base)} → {actionName(edit.option)}</span>
                      </summary>
                      <p>本步 · {prior.branch.winner === after.winner
                        ? "胜方不变"
                        : camp(prior.branch.winner) + " → " + camp(after.winner)}</p>
                      {!changes.length && <span>夜袭、出局、放逐和警徽去向都没变。</span>}
                      {changes.map(change => (
                        <span key={change.key}>{change.key}{"　"}{change.before} → {change.after}</span>
                      ))}
                    </details>
                  </li>
                );
              })}
            </ol>
          </>
        )}
        {choice ? (
          <>
            <div className="nightInputs">
              <label>
                行动时机
                <select
                  aria-label="行动时机"
                  disabled={pending}
                  value={index}
                  onChange={(e) => { select(Number(e.target.value)); change(""); setError(""); }}
                >
                  {choices.map((c, i) => (
                    <option key={i} value={i}>{roundName(c)} · {who(c.seat)}{c.round !== "night" && c.weight === 1.5 ? " ♛" : ""}</option>
                  ))}
                </select>
              </label>
              <label>
                改用行动
                <select
                  aria-label="改用行动"
                  disabled={pending}
                  value={option}
                  onChange={(e) => change(e.target.value)}
                >
                  <option value="">选择另一手</option>
                  {choice.options.filter((o) => o !== choice.base).map((o) => (
                    <option key={o} value={o}>{actionName(o)}</option>
                  ))}
                </select>
              </label>
            </div>
            <p>
              原定{actionName(choice.base)}。
              {choice.base.startsWith("attack:") && "只改一人的提议，目标由狼队合票决定。"}
              {choice.round !== "night" && choice.weight === 1.5 && "警长这票计 1.5 票。"}
              {choice.round === "pk" && "加赛只能投给平票席。"}
            </p>
            <div className="between">
              <button
                className="compareStep" type="button" disabled={pending} aria-expanded={!!alternatives}
                onClick={() => alternatives
                  ? setHistory([...history.slice(0, -1), { ...latest, comparison: undefined }])
                  : simulate(edits, point)}
              >{alternatives ? "收起对照" : "比较这一手"}</button>
              {!!losing.length && (
                <button ref={challenge} type="button" className="compareStep" disabled={pending}
                  onClick={() => { setError(""); setPuzzle(losing[0]); }}>替败方翻盘</button>
              )}
            </div>
          </>
        ) : <p>这条路线已没有可改动的行动。</p>}
        {error && <p role="alert">{error}</p>}
        <div className="nightControls">
          {!!edits.length && (
            <button type="button" className="lineBtn" disabled={pending} onClick={() => {
              const prior = history.at(-2)!;
              const last = edits.at(-1)!;
              reset(prior.choices.findIndex(c => c.day === last.day && c.round === last.round && c.seat === last.seat));
              setHistory(history.slice(0, -1));
            }}>撤回上一步</button>
          )}
          {choice && (!alternatives || option) && (
            <button type="button" className="goldBtn" disabled={!option || pending} onClick={() => play(option)}>
              {pending ? "推演中…" : "演到终局"}
            </button>
          )}
        </div>
        {alternatives && (
          <Alternatives branch={branch} choice={choice} players={players} items={alternatives} play={play} pending={pending} />
        )}
        {!!edits.length && <BranchLog key={edits.length} players={players} events={branch.events} label="接手" />}
      </div>
    </Modal>
  );
}
