"use client";

import { useParams } from "next/navigation";
import Link from "next/link";
import { useRef, useState } from "react";
import { Journal, Marks, Mark } from "@/components/table/Journal";
import { Flight, Identity } from "@/components/table/Effects";
import { Icon } from "@/components/table/Icon";
import Portrait from "@/components/table/Portrait";
import Shell from "@/components/table/Shell";
import { TurnActions } from "@/components/table/TurnActions";
import { Option, roles, wolf } from "@/components/table/model";
import { ballotRounds, describe, phaseText, position, total } from "@/components/table/narration";
import { saveSession } from "@/components/table/offline";
import { useTable } from "@/components/table/useTable";
import "./table.css";

export default function TablePage() {
  const { id } = useParams<{ id: string }>();
  return <Match key={id} id={id} />;
}

function Match({ id }: { id: string }) {
  const play = useTable(id);
  const stage = useRef<HTMLDivElement>(null);
  const key = "moon.notes." + id;
  const [marks, setMarks] = useState<Marks>(() => {
    if (typeof window === "undefined") return {};
    try {
      return JSON.parse(sessionStorage.getItem(key) || "{}") || {};
    } catch {
      return {};
    }
  });
  function mark(seat: number, value: Mark) {
    const next = { ...marks, [seat]: marks[seat] === value ? undefined : value };
    setMarks(next);
    saveSession(key, next);
  }
  const {
    table,
    event,
    finished,
    atTip,
    cursor,
    seek,
    prompt,
    send,
    busy,
    running,
    setRunning,
    step,
    setSpeed,
    speed,
  } = play;
  const [selection, select] = useState<{ revision: number; option?: Option }>();
  const issue = play.error && (
    <div className="issue" role="alert">
      {play.error}
      <button className="lineBtn" onClick={play.sync}>
        重新同步
      </button>
      <Link href="/">回村</Link>
    </div>
  );
  if (!table || !event)
    return (
      <Shell table>
        <main className="loading">{issue || "正在入座…"}</main>
      </Shell>
    );
  const { players, events, human, winner, revision } = table;
  const writing = !!human && !play.review && !finished;
  const chosen = selection?.revision === revision ? selection.option : undefined;
  const visible = events.slice(0, cursor);
  const rounds = ballotRounds(visible);
  const currentVotes = event.kind === "vote" ? rounds.at(-1)?.targets : undefined;
  const chapters =
    play.review || finished
      ? events.filter((e) => e.kind === "night" || e.kind === "day" || e.kind === "end")
      : [];
  const nextChapter = chapters.find((e) => e.seq > cursor);
  const dead = new Set(visible.filter((e) => e.kind === "death").map((e) => e.target));
  const sheriff = visible.filter((e) => e.kind === "badge").at(-1)?.target;
  const night = visible.filter((e) => e.kind === "night" || e.kind === "day").at(-1)?.kind === "night";
  const actor = prompt ? human : event.actor;
  const phase = prompt?.phase || event.phase;
  const mine = players.find((p) => p.seat === human);
  const targetOptions = prompt?.options.filter((o) => o.target && o.type !== "witch_save") || [];
  const phaseName = phaseText[phase] || (night ? "夜间行动" : "白天推理");
  const result = winner === "wolf" ? "狼人阵营获胜" : "好人阵营获胜";
  const overnight =
    event.kind === "day"
      ? visible.filter((e) => e.kind === "death" && e.day === event.day).map((e) => e.target + " 号")
      : [];
  const summary = overnight.length
    ? "天亮了，昨夜" + overnight.join("、") + "出局。"
    : describe(event, players);
  const paused = !running || !!prompt || finished;
  function revisit(seq: number) {
    setRunning(false);
    seek(seq);
    stage.current?.scrollIntoView({ block: "nearest" });
  }
  function fast() {
    if (nextChapter) seek(nextChapter.seq);
    else if (atTip) step();
    else seek(events.length);
  }
  return (
    <Shell table onHelp={play.setHelp}>
      {play.dealing && mine?.role && <Identity role={mine.role} close={play.accept} />}
      <main className={"wrap playLayout " + (night ? "byNight" : "byDay")}>
        <div className="gameBar">
          <div className="phaseChip">
            <Icon name={night ? "moon" : "sun"} />
            <strong>
              第 {event.day} {night ? "夜" : "天"}
            </strong>
            <span>{finished ? "终局" : phaseName}</span>
          </div>
          <div className="gameInfo">
            <span>
              {players.length - dead.size} / {players.length} 存活
            </span>
            <b>
              {mine?.role ? (
                <>
                  <span>我的身份 · </span>
                  {roles[mine.role][0]}
                </>
              ) : (
                "上帝视角"
              )}
            </b>
          </div>
        </div>
        {(play.offline || play.pending) && (
          <div className="offlineNotice" role="status">
            <span>
              {play.pending
                ? "行动待同步 · 恢复连接后核对本轮结果"
                : "当前离线 · 可回看已收到的消息，发言会暂存在此页"}
            </span>
            <button className="lineBtn" onClick={play.sync}>
              立即同步
            </button>
          </div>
        )}
        {issue}
        {(play.review || finished) && (
          <div className="chapters" aria-label="回看对局">
            <span>回看</span>
            {chapters.map((e) => (
              <button
                key={e.seq}
                onClick={() => {
                  seek(e.seq);
                  setRunning(e.kind !== "end");
                }}
              >
                {e.kind === "end" ? "终局" : e.day + (e.kind === "night" ? " 夜" : " 天")}
              </button>
            ))}
          </div>
        )}
        <div className="playGrid">
          <div className="stage" ref={stage}>
            <div className="felt">
              <div className="tableRing" aria-hidden="true" />
              <Flight event={event} key={"line" + event.seq} count={players.length} />
              <div className="seats">
                {players.map((p) => {
                  const { x, y } = position(p.seat, players.length);
                  const option = targetOptions.find((o) => o.target === p.seat);
                  const gone = dead.has(p.seat);
                  const votes = currentVotes?.get(p.seat);
                  const role = p.known || finished ? p.role : undefined;
                  const check = visible.find((e) => e.kind === "check" && e.target === p.seat);
                  const label = role
                    ? roles[role][0]
                    : check
                      ? "验 · " + check.text
                      : visible.some((e) => e.kind === "reveal" && e.target === p.seat)
                        ? "白痴"
                        : writing
                          ? marks[p.seat] || ""
                          : "";
                  const focused = actor === p.seat;
                  return (
                    <button
                      key={p.seat}
                      className={[
                        "seat",
                        focused ? "acting" : "",
                        gone ? "gone" : "",
                        option ? "legal" : "",
                        chosen?.target === p.seat ? "selected" : "",
                        wolf(role) ? "red" : "",
                        event.target === p.seat ? "receiving" : "",
                      ].join(" ")}
                      style={{ left: x + "%", top: y + "%" }}
                      aria-label={[
                        p.seat + "号",
                        p.name,
                        label,
                        gone && "已出局",
                        votes && total(votes) + "票",
                      ]
                        .filter(Boolean)
                        .join(" ")}
                      disabled={!option || busy}
                      onClick={() =>
                        select({ revision, option: chosen?.id === option?.id ? undefined : option })
                      }
                    >
                      <span className="avatar">
                        <Portrait seat={p.seat} />
                        <b>{p.seat}</b>
                        {sheriff === p.seat && (
                          <span className="badge" aria-label="警长">
                            <Icon name="crown" size={18} />
                          </span>
                        )}
                        {votes && (
                          <span className="seatVotes" key={votes.length}>
                            {total(votes)} 票
                          </span>
                        )}
                        {gone && <span className="deadTag">出局</span>}
                        {chosen?.target === p.seat && (
                          <span className="selection">
                            <Icon name="tick" size={26} />
                          </span>
                        )}
                      </span>
                      <span className="seatCaption">
                        <strong>{p.name}</strong>
                        <small className={label === "疑狼" ? "red" : undefined}>{label}</small>
                      </span>
                    </button>
                  );
                })}
              </div>
              <div className="announcement" key={event.seq}>
                <div className="announcer">
                  <Icon
                    name={
                      finished
                        ? "crown"
                        : event.kind === "vote"
                          ? "vote"
                          : event.kind === "check"
                            ? "eye"
                            : night
                              ? "moon"
                              : "sun"
                    }
                  />
                  {finished
                    ? result
                    : event.kind === "speech"
                      ? event.actor + " 号 " + players[event.actor! - 1].name + " · " + phaseText[event.phase]
                      : event.kind === "vote"
                        ? event.text + (event.weight === 1.5 ? " · 1.5 票" : "投票")
                        : event.private
                          ? human
                            ? "私人情报"
                            : "夜间行动"
                          : "法官播报"}
                </div>
                <p aria-live="polite">{summary}</p>
              </div>
            </div>
            <div className="commandPanel">
              {finished ? (
                <div className="turnRow">
                  <div>
                    <strong>
                      {mine ? (wolf(mine.role) === (winner === "wolf") ? "你赢了" : "惜败") : "本局结束"}
                    </strong>
                    <small>{result} · 全部身份已揭晓</small>
                  </div>
                  <div className="actionBtns">
                    <button
                      className="lineBtn"
                      onClick={() => {
                        seek(1);
                        setRunning(true);
                      }}
                    >
                      回看本局
                    </button>
                    <Link href="/" className="goldBtn">
                      再来一局
                    </Link>
                  </div>
                </div>
              ) : prompt ? (
                <TurnActions
                  key={revision}
                  draftKey={"moon.draft." + id + "." + revision}
                  prompt={prompt}
                  chosen={chosen}
                  setChosen={(option) => select({ revision, option })}
                  send={send}
                  busy={busy}
                />
              ) : (
                <div className="controls">
                  <button
                    className="roundControl"
                    onClick={() => setRunning(!running)}
                    aria-label={running ? "暂停" : "播放"}
                  >
                    <Icon name={running ? "pause" : "play"} />
                  </button>
                  <button
                    onClick={() => {
                      setRunning(false);
                      step();
                    }}
                    disabled={busy}
                    aria-label="下一条"
                  >
                    <Icon name="next" />
                  </button>
                  <button
                    className="speed"
                    onClick={() => setSpeed(speed === 4 ? 1 : speed * 2)}
                    aria-label="切换播放速度"
                  >
                    {speed}×
                  </button>
                  <span className="progress">
                    <i style={{ width: (cursor / events.length) * 100 + "%" }} />
                  </span>
                  <button onClick={fast} className="skip" disabled={busy}>
                    <Icon name="fast" size={18} />
                    {busy
                      ? "同步中"
                      : nextChapter
                        ? "下一节"
                        : atTip
                          ? "下一夜"
                          : table.prompt?.kind === "CONTINUE" || winner
                            ? "本轮末尾"
                            : "到我行动"}
                  </button>
                </div>
              )}
            </div>
          </div>
          <Journal
            marks={marks}
            rounds={rounds}
            revisit={play.review || finished ? revisit : undefined}
            mark={writing ? mark : undefined}
            visible={visible}
            players={players}
            human={human}
            finished={finished}
            paused={paused}
            prompt={!!prompt}
          />
        </div>
      </main>
    </Shell>
  );
}
