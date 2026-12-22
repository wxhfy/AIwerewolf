"use client";

import Speech from "./Speech";
import type { useRoomStream } from "@/hooks/useRoomStream";
import { apiUrl } from "@/lib/api";
import Link from "next/link";
import { CSSProperties, useCallback, useMemo, useRef, useState } from "react";
import { Journal, Marks, Mark } from "@/components/table/Journal";
import { Scene } from "./Scene";
import { MatchScores } from "@/components/review/MatchScores";
import { Flight, Identity } from "@/components/table/Effects";
import { Icon } from "@/components/table/Icon";
import Portrait from "@/components/table/Portrait";
import Shell from "@/components/table/Shell";
import { votePlan } from "./votePlan";
import { TurnActions } from "@/components/table/TurnActions";
import { Option, roles, wolf } from "@/components/table/model";
import { ballotRounds, describe, isNight, phaseText, total } from "@/components/table/narration";
import { saveSession } from "@/components/table/offline";
import type { useTable } from "@/components/table/useTable";
import "./table.css";

type Play = ReturnType<typeof useTable> | ReturnType<typeof useRoomStream>;

export function MatchBoard({ id, play }: { id: string; play: Play }) {
  const room = "room" in play ? play.room : undefined;
  const quick = "send" in play ? play : undefined;
  const busy = !!quick?.busy;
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
  const mark = useCallback(
    (seat: number, value: Mark) => {
      const next = { ...marks, [seat]: marks[seat] === value ? undefined : value };
      setMarks(next);
      saveSession(key, next);
    },
    [marks, key],
  );
  const {
    table,
    event: current,
    finished,
    atTip,
    cursor,
    seek,
    prompt,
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
  // Playback controls and seat selection leave the visible timeline unchanged.
  const visible = useMemo(() => table?.events.slice(0, cursor) ?? [], [table?.events, cursor]);
  const { rounds, dead, checks, revealed } = useMemo(() => {
    const dead = new Set<number>();
    const checks = new Map<number, string>();
    const revealed = new Set<number>();
    for (const e of visible) {
      if (!e.target) continue;
      if (e.kind === "death") dead.add(e.target);
      if (e.kind === "check" && !checks.has(e.target)) checks.set(e.target, e.text);
      if (e.kind === "reveal") revealed.add(e.target);
    }
    return { rounds: ballotRounds(visible), dead, checks, revealed };
  }, [visible]);
  const revisit = useCallback(
    (seq: number) => {
      setRunning(false);
      seek(seq);
      stage.current?.scrollIntoView({ block: "nearest" });
    },
    [setRunning, seek],
  );
  if (!table)
    return (
      <Shell table>
        <main className="loading">{issue || "正在入座…"}</main>
      </Shell>
    );
  const { players, events, human, winner, revision } = table;
  const opponent = quick?.table?.model_opponent;
  const event = current || {
    day: 1,
    phase: "SETUP",
    kind: "setup",
    seq: 0,
    actor: null,
    target: null,
    text: "等待开局",
    private: false,
  };
  const waiting = !!room && !winner && (atTip || !current);
  const writing = !!human && !play.review && !finished;
  const chosen = selection?.revision === revision ? selection.option : undefined;
  const activeChapter = visible.findLast((e) => ["night", "day", "end"].includes(e.kind));
  const currentVotes = event.kind === "vote" ? rounds.at(-1)?.targets : undefined;
  const chapters =
    play.review || finished
      ? events.filter((e) => e.kind === "night" || e.kind === "day" || e.kind === "end")
      : [];
  const nextChapter = chapters.find((e) => e.seq > cursor);
  const sheriff = visible.findLast((e) => e.kind === "badge")?.target;
  const night = !current || isNight(visible);
  const actor = prompt ? human : event.actor;
  const phase = prompt?.phase || event.phase;
  const mine = players.find((p) => p.seat === human);
  const targetOptions = prompt?.options.filter((o) => o.target && o.type !== "witch_save") || [];
  const phaseName = !current ? "等待开局" : phaseText[phase] || (night ? "夜间行动" : "白天推理");
  const result = winner === "wolf" ? "狼人阵营获胜" : "好人阵营获胜";
  const overnight =
    event.kind === "day"
      ? visible.filter((e) => e.kind === "death" && e.day === event.day).map((e) => e.target + " 号")
      : [];
  const [reply, ...followups] = visible.filter((line, index) => {
    if (line.day !== event.day) return false;
    if (line.pledge || line.retort) return true;
    // An addressed model reply continues the exchange without implying a vote.
    const question = visible[index - 1];
    return opponent && line.actor === opponent.seat && line.kind === "speech" && !line.private &&
      line.phase === "DAY_SPEECH" && question?.actor === human && question.addressed === line.actor;
  });
  const ballot = rounds.at(-1)?.proof;
  const proof =
    ballot && ballot.vote.seq === event.seq
      ? ballot.reply.pledge === event.target
        ? "，兑现了刚才的报票"
        : `，刚才说的却是 ${ballot.reply.pledge} 号`
      : "";
  const summary = !current
    ? "村民已入座，等待模型行动。"
    : overnight.length
      ? "天亮了，昨夜" + overnight.join("、") + "出局。"
      : describe(event, players) + proof;
  const speaking = event.kind === "speech" || event.kind === "whisper";
  const speaker = event.actor && players[event.actor - 1];
  const headline = finished
    ? result
    : !current
      ? "等候开局"
      : speaking && speaker
        ? event.actor + " 号  " + speaker.name + (event.addressed ? "  问 " + event.addressed + " 号" : "")
        : event.kind === "vote"
          ? event.text + "投票"
          : event.kind === "night"
            ? "天黑请闭眼"
            : event.kind === "day"
              ? "天亮请睁眼"
              : event.kind === "check"
                ? "查验结果"
                : event.private
                  ? human
                    ? "私人情报"
                    : "夜间行动"
                  : "法官播报";
  const paused = !running || !!prompt || finished;
  function fast() {
    if (nextChapter) seek(nextChapter.seq);
    else if (atTip) step();
    else seek(events.length);
  }
  return (
    <Shell table model={!!room} onHelp={play.setHelp}>
      {quick?.dealing && mine?.role && <Identity role={mine.role} close={quick.accept} />}
      {!quick?.dealing && current && ["day", "night", "end"].includes(current.kind) && (
        <Scene turn={current} result={result} key={current.seq} speed={speed} />
      )}
      <main className={"wrap playLayout " + (night ? "byNight" : "byDay")}>
        {opponent && (
          <div className="modelStatus mixedStatus" role="status">
            <span>{opponent.seat} 号模型席</span>
            <span>
              {busy && !quick?.pending && !play.offline
                ? "等待牌桌回应…"
                : `模型决策 ${opponent.decisions} 次 · 本地接管 ${opponent.fallbacks} 次`}
            </span>
          </div>
        )}
        {room && !winner && (
          <div className="modelStatus">
            <span role="status">
              {room.paused ? "服务端已暂停" : room.notice || (waiting ? "等待下一步" : "模型对局进行中")}
            </span>
            <button onClick={room.toggleRoom} disabled={room.changing || play.offline || !!play.error}>
              {room.changing ? "正在确认" : room.paused ? "继续对局" : "暂停对局"}
            </button>
          </div>
        )}
        {(play.offline || quick?.pending) && (
          <div className="offlineNotice" role="status">
            <span>
              {quick?.retryAt
                ? "行动待同步 · 已保存，稍后自动重试"
                : quick?.pending
                  ? "行动待同步 · 恢复连接后核对本轮结果"
                  : "当前离线 · 可回看已收到的消息"}
            </span>
            {!quick?.retryAt && !issue && (
              <button className="lineBtn" onClick={play.sync}>
                立即同步
              </button>
            )}
          </div>
        )}
        {issue}
        <div className="playGrid">
          <div className="stage" ref={stage}>
            <section className={"panorama" + (finished ? " conclusion" : "")}>
              <div className="landscape" aria-hidden="true" />
              <div className="mistRibbon" aria-hidden="true" />
              <div className={"announcement" + (speaking ? " speechText" : "")} key={event.seq}>
                <div className="phaseChip">
                  <Icon name={night ? "moon" : "sun"} size={17} />
                  <strong>
                    第 {event.day} {night ? "夜" : "天"}
                  </strong>
                  <span>
                    {finished
                      ? "终局"
                      : event.kind === "whisper"
                        ? "狼队密议"
                        : event.hearing
                          ? "票前对质"
                          : event.retort
                          ? "回应追问"
                          : event.pledge
                            ? "当面回应"
                            : phaseName}
                  </span>
                  {speaking && speaker && speaker.style && (
                    <span className="temper" title={speaker.habit}>
                      {speaker.style}
                    </span>
                  )}
                </div>
                <h1 className="announcer">{headline}</h1>
                {speaking ? (
                  <Speech text={summary} animate={!paused && speed === 1} />
                ) : (
                  <p aria-live="polite">
                    {event.kind === "night"
                      ? "夜幕降临，村民回到了各自的家中。"
                      : event.kind === "day" && !overnight.length
                        ? "新的一天开始了。"
                        : summary}
                  </p>
                )}
              </div>
            </section>
            <div className="gameBar">
              <div className="gameInfo">
                <strong>
                  {mine?.role ? "我的身份 · " + roles[mine.role][0] : room ? "模型房" : "旁观席"}
                </strong>
                {!mine && <span>上帝视角</span>}
              </div>
              <span>
                {players.length - dead.size} / {players.length} 存活
              </span>
            </div>
            <div
              className="seats"
              data-count={players.length}
              style={
                {
                  "--seats": players.length,
                  "--mobile-seats": Math.ceil(players.length / (players.length > 10 ? 3 : 2)),
                } as CSSProperties
              }
            >
              <Flight event={event} key={"line" + event.seq} count={players.length} />
              {players.map((p) => {
                const option = targetOptions.find((o) => o.target === p.seat);
                const gone = dead.has(p.seat);
                const votes = currentVotes?.get(p.seat);
                const role = (p.known || finished) && p.role && roles[p.role] ? p.role : undefined;
                const check = checks.get(p.seat);
                const label = role
                  ? roles[role][0]
                  : check !== undefined
                    ? "验·" + check
                    : revealed.has(p.seat)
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
                    title={p.habit ? p.style + " · " + p.habit : undefined}
                    aria-label={[p.seat + "号", p.name, label, gone && "已出局", votes && total(votes) + "票"]
                      .filter(Boolean)
                      .join(" ")}
                    aria-pressed={option ? chosen?.id === option.id : undefined}
                    disabled={!option || busy}
                    onClick={() =>
                      select({ revision, option: chosen?.id === option?.id ? undefined : option })
                    }
                  >
                    <span className="avatar">
                      <Portrait seat={p.seat} persona={room ? p.name : undefined} />
                      <b>{String(p.seat).padStart(2, "0")}</b>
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
            <div className="commandPanel" data-your-turn={(!!prompt && !busy) || undefined}>
              {finished ? (
                <div className="ending">
                  <div className="turnRow">
                    <div>
                      <strong>
                        {mine ? (wolf(mine.role) === (winner === "wolf") ? "你赢了" : "惜败") : "本局结束"}
                      </strong>
                      <small>{room ? room.eventCount + " 条事件 · " : ""}全部身份已揭晓</small>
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
                      {room && (
                        <Link
                          href={"/games/" + room.match + "/report?room=" + room.roomId}
                          className="goldBtn"
                        >
                          查看复盘
                        </Link>
                      )}
                      <Link href={room ? "/arena" : "/"} className={room ? "lineBtn" : "goldBtn"}>
                        再来一局
                      </Link>
                    </div>
                  </div>
                  {room?.match && <MatchScores matchId={room.match} offline={play.offline} />}
                </div>
              ) : prompt && quick ? (
                <TurnActions
                  key={revision}
                  draftKey={"moon.draft." + id + "." + revision}
                  prompt={prompt}
                  role={mine?.role}
                  nightAction={visible.findLast(
                    (e) =>
                      e.private &&
                      e.actor === human &&
                      e.day === event.day &&
                      (e.kind === "skill" || e.kind === "check"),
                  )}
                  reply={reply}
                  players={players}
                  followups={followups}
                  visible={visible}
                  hearingLines={
                    prompt.kind === "HEARING"
                      ? visible.filter((e) => !e.private && e.kind === "speech" && e.day === event.day)
                      : undefined
                  }
                  plan={
                    human && prompt.kind === "VOTE" && targetOptions.length
                      ? votePlan(
                          players.map((p) => p.seat),
                          human,
                          targetOptions.map((o) => o.target!),
                          visible,
                          event.day,
                        )
                      : undefined
                  }
                  chosen={chosen}
                  setChosen={(option) => select({ revision, option })}
                  send={quick.send}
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
                    disabled={busy || waiting}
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
                    <i style={{ width: (cursor / Math.max(1, events.length)) * 100 + "%" }} />
                  </span>
                  <button onClick={fast} className="skip" disabled={busy || waiting}>
                    <Icon name="fast" size={18} />
                    {waiting
                      ? "已到最新"
                      : busy
                        ? "同步中"
                        : nextChapter
                          ? "下一节"
                          : room && !winner
                            ? "到最新"
                            : atTip
                              ? "下一夜"
                              : table.prompt?.kind === "CONTINUE" || winner
                                ? "本轮末尾"
                                : "到我行动"}
                  </button>
                </div>
              )}
            </div>
            {(play.review || finished) && (
              <div className="chapters" aria-label="回看对局">
                <span>章节</span>
                {chapters.map((e) => (
                  <button
                    key={e.seq}
                    aria-current={e.seq === activeChapter?.seq ? "step" : undefined}
                    onClick={() => {
                      seek(e.seq);
                      setRunning(e.kind !== "end");
                    }}
                  >
                    {e.kind === "end" ? "终局" : e.day + (e.kind === "night" ? " 夜" : " 天")}
                  </button>
                ))}
                {room && (
                  <a href={apiUrl("/api/replay/" + room.match + ".json?show_private=true")} download>
                    导出对局记录
                  </a>
                )}
              </div>
            )}
          </div>
          <Journal
            source={quick && finished && winner ? { id, winner } : undefined}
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
