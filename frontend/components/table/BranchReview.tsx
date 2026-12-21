import { useEffect, useRef, useState } from "react";
import { compareBranches, type Branch, type BranchPair, type NightEdit } from "@/components/table/transport";
import { TableError } from "./errors";
import { roles, type Player, type Turn } from "./model";
import { Modal } from "./Shell";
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
      {events.some((e) => e.kind === "night") && (
        <NightReplay key={path} id={source.id} vote={vote} target={target} players={players} path={path} />
      )}
      <BranchLog key={"log-" + path} players={players} events={events} label={path === "control" ? "原投" : "改投"} />
    </section>
  );
}

const nightVerbs: Record<string, string> = {
  attack: "提议夜袭", divine: "查验", guard: "守护", "witch:poison": "毒杀", "witch:save": "救下",
};

function actionName(option: string) {
  if (option === "witch:hold") return "保留药剂";
  const split = option.lastIndexOf(":");
  return nightVerbs[option.slice(0, split)] + " " + option.slice(split + 1) + " 号";
}

function NightReplay({ id, vote, target, path, players }: {
  id: string;
  vote: Turn;
  target: number;
  path: keyof BranchPair;
  players: Player[];
}) {
  // 每步都是从原局开始的只读重放。撤回仅移除本地结果，不回写行动。
  const [history, setHistory] = useState<{ edits: NightEdit[]; branch: Branch }[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [index, select] = useState(0);
  const [option, change] = useState("");
  const opener = useRef<HTMLButtonElement>(null);
  const generation = useRef(0);
  const latest = history.at(-1);
  const initial = history[0]?.branch;

  function reset() {
    select(0);
    change("");
    setError("");
  }

  async function simulate(edits: NightEdit[]) {
    const ticket = ++generation.current;
    setPending(true);
    setError("");
    try {
      const branch = (await compareBranches(id, vote.seq, target, { path, edits }))[path];
      if (ticket !== generation.current) return;
      if (!branch.night_choices) throw new Error("missing choices");
      setHistory([...history, { edits, branch }]);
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
        {pending ? "正在复盘…" : "接手夜晚"}
      </button>
      {error && <p role="alert">{error}</p>}
    </>
  );

  const { edits, branch } = latest;
  const previous = edits.at(-1)?.day ?? vote.day;
  const choices = branch.night_choices!.filter((c) => c.day > previous);
  const choice = choices[index];
  const who = (seat: number) => seat + " 号 " + roles[players[seat - 1].role!][0];

  return (
    <Modal title="接手夜晚" close={close}>
      <div className="nightReplay">
        <p>第 {vote.day} 天 · {vote.actor} 号{path === "control" ? "原投 " + vote.target : "改投 " + target} 号</p>
        <p>每夜可替一人改一次行动，其余交给本地策略。关闭后清空推演，原局不变。</p>
        {!!edits.length && (
          <>
            <ol className="nightSteps">
              {edits.map((edit) => {
                const base = branch.night_choices!.find(c => c.day === edit.day && c.seat === edit.seat)!.base;
                return (
                  <li key={edit.day}>
                    第 {edit.day} 夜 · {who(edit.seat)}
                    <span>{actionName(base)} → {actionName(edit.option)}</span>
                  </li>
                );
              })}
            </ol>
            <div role="status" className="nightOutcome">
              <span>自动 · {moment(initial.events)} · {camp(initial.winner)}</span>
              <span>接手 · {moment(branch.events)} · {camp(branch.winner)}</span>
              <strong>{branch.winner === initial.winner ? "胜方不变" : "胜负逆转"}</strong>
            </div>
            {firstChange({ control: history.at(-2)!.branch, changed: branch }, players,
              edits.length === 1 ? "自动" : "上一步", "接手")}
          </>
        )}
        {choice ? (
          <>
            <div className="nightInputs">
              <label>
                夜间身份
                <select
                  aria-label="夜间身份"
                  disabled={pending}
                  value={index}
                  onChange={(e) => { select(Number(e.target.value)); change(""); setError(""); }}
                >
                  {choices.map((c, i) => (
                    <option key={i} value={i}>第 {c.day} 夜 · {who(c.seat)}</option>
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
            <p>原定{actionName(choice.base)}。{choice.base.startsWith("attack:") && "只改一人的提议，目标由狼队合票决定。"}</p>
          </>
        ) : <p>这条路线已没有可改动的夜间行动。</p>}
        {error && <p role="alert">{error}</p>}
        <div className="nightControls">
          {!!edits.length && (
            <button type="button" className="lineBtn" disabled={pending} onClick={() => {
              reset();
              setHistory(history.slice(0, -1));
            }}>撤回上一步</button>
          )}
          {choice && (
            <button type="button" className="goldBtn" disabled={!option || pending} onClick={() =>
              simulate([...edits, { day: choice.day, seat: choice.seat, option }])
            }>{pending ? "推演中…" : "演到终局"}</button>
          )}
        </div>
        {!!edits.length && <BranchLog key={edits.length} players={players} events={branch.events} label="接手" />}
      </div>
    </Modal>
  );
}
