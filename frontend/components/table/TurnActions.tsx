import { readSession, saveSession } from "./offline";
import { useState } from "react";
import { PackCouncil, councilOrder } from "./PackCouncil";
import { Option, Player, Prompt, Role, Turn, wolf } from "./model";
import { instructions, verbs } from "./narration";
import { VoteScratchpad } from "./VoteScratchpad";
import type { votePlan } from "./votePlan";
import { publicReports } from "./publicReports";
import { Icon } from "./Icon";

type Props = {
  prompt: Prompt;
  players: Player[];
  followups: Turn[];
  hearingLines?: Turn[];
  visible: Turn[];
  role?: Role;
  nightAction?: Turn;
  reply?: Turn;
  plan?: ReturnType<typeof votePlan>;
  chosen?: Option;
  setChosen: (option?: Option) => void;
  send: (id: string, speech?: string) => void;
  busy: boolean;
  draftKey: string;
};

export function TurnActions({
  prompt,
  players,
  followups,
  hearingLines,
  visible,
  role,
  nightAction,
  reply,
  plan,
  chosen,
  setChosen,
  send,
  busy,
  draftKey,
}: Props) {
  const [speech, setSpeech] = useState(() => readSession<string>(draftKey) || "");
  const [recipient, address] = useState(() => readSession<number>(draftKey + ".to"));
  const [planning, setPlanning] = useState(false);
  const kind = prompt.kind;
  const updated = followups.findLast((e) => e.actor === reply?.actor)?.retort;
  const promise = updated ?? reply?.pledge;
  const statement =
    reply &&
    (!promise
      ? `${reply.actor} 号已回应`
      : reply.pledge && updated && updated !== reply.pledge
      ? `${reply.actor} 号先报 ${reply.pledge} 号，后改口投 ${updated} 号`
      : `${reply.actor} 号报票 ${promise} 号`);
  if (kind === "HEARING") {
    const question = hearingLines?.findLast((event) => event.hearing === "question");
    const challenger = question?.actor && players[question.actor - 1];
    return (
      <section className="hearing" aria-labelledby="hearing-title">
        <div className="hearingHeading">
          <h2 id="hearing-title">票前对质</h2>
          {challenger && <span>{challenger.seat} 号 {challenger.name} 点你的名</span>}
        </div>
        <p>可公开引用一句桌上的原话。引用可能影响对方，票型仍会在收齐后公开。</p>
        <div className="hearingOptions">
          {prompt.options.map(({ id, evidence }) => {
            if (!evidence) return null;
            const source = hearingLines?.find((event) => event.seq === evidence.seq);
            const speaker = source?.actor && players[source.actor - 1];
            if (!source || !speaker) return null;
            return (
              <button key={id} type="button" disabled={busy} onClick={() => send(id)}>
                <strong>引用 {speaker.seat} 号 {speaker.name} 的原话 · 指向 {evidence.subject} 号</strong>
                <q>{source.text}</q>
              </button>
            );
          })}
        </div>
        <button className="lineBtn hearingPass" type="button" disabled={busy} onClick={() => send("pass")}>
          不接话，直接投票
        </button>
      </section>
    );
  }
  if (prompt.options[0].type === "talk") {
    const canAsk = prompt.options.some((o) => o.type === "ask");
    const answer = prompt.phase === "DAY_SPEECH" ? reply : undefined;
    const presses = prompt.options.filter((o) => o.type === "press");
    const last = followups.at(-1) ?? answer;
    const seat = chosen?.target ?? (answer && (recipient || last?.actor));
    const press = presses.find((o) => o.id === "press:" + seat);
    const stance = last?.retort ?? last?.pledge;
    const claim = press && publicReports(visible, players.length).findLast(r => r.actor === seat);
    function suggested(label: string, text: string) {
      const join = speech && !/[，。！？；、,.!?;]$/.test(speech) ? "。" : "";
      const draft = speech + join + text;
      return (
        <button
          type="button"
          disabled={busy || draft.length > 140 || speech.includes(text)}
          onClick={() => write(draft)}
        >
          {label}
        </button>
      );
    }
    function write(line: string) {
      setSpeech(line);
      saveSession(draftKey, line);
    }
    return (
      <>
        {(canAsk || answer) && (
          <div className="debate" aria-label="当面对质">
            <span aria-live="polite">
              {answer
                ? statement
                : seat
                  ? `点名 ${seat} 号`
                  : presses.length
                    ? "点头像问票，或写下问题当面问"
                    : "点头像问票，听完还能发言"}
            </span>
            <div>
              {canAsk && chosen?.type === "ask" && (
                <button className="askSeat" disabled={busy} onClick={() => send(chosen.id)}>
                  问 {seat} 号投谁
                </button>
              )}
              {claim && suggested(`问${claim.target}号${claim.claim}`, claim.claim === "查杀"
                ? `要是${claim.target}号翻好人，查杀怎么说？`
                : `要是${claim.target}号翻狼，金水怎么说？`)}
              {seat && suggested("质疑", `我怀疑${seat}号。你敢把这票的理由讲明白吗？`)}
              {seat && suggested("力保", `我保${seat}号。明天要是看错了，我来解释。`)}
              {answer && promise && promise !== 1 && suggested("跟票", `我跟${answer.actor}号，今天投${promise}号。`)}
              {seat && wolf(role) && suggested("假跳预言家", `我跳预言家，查杀${seat}号。`)}
              {role === "Witch" &&
                nightAction?.text === "使用解药救下" &&
                suggested("报用药", `我是女巫。昨晚我给${nightAction.target}号用了解药。`)}
              {role === "Guard" &&
                nightAction?.text === "守护" &&
                suggested("报守护", `我是守卫，昨晚守了${nightAction.target}号。守过不代表他一定是好人。`)}
              {role === "Hunter" &&
                seat &&
                suggested("亮猎人", `我是猎人。要是真把我投出去，我会盯着${seat}号。`)}
              {role === "Seer" &&
                nightAction?.kind === "check" &&
                suggested(
                  "报查验",
                  nightAction.text === "狼人"
                    ? `我是预言家，查杀${nightAction.target}号。`
                    : `我是预言家，昨晚验了${nightAction.target}号，是好人。`,
                )}
            </div>
          </div>
        )}
        {press && seat && (
          <div className="followUp">
            {answer && (
              <>
                <label>
                  追问
                  <select
                    aria-label="追问对象"
                    disabled={busy}
                    value={seat}
                    onChange={(e) => {
                      address(Number(e.target.value));
                      saveSession(draftKey + ".to", Number(e.target.value));
                    }}
                  >
                    {presses.map((o) => {
                      const n = Number(o.id.slice(6));
                      return (
                        <option value={n} key={n}>
                          {n} 号 {players[n - 1].name}
                        </option>
                      );
                    })}
                  </select>
                </label>
                <small>还可问 {2 - followups.length} 次</small>
                {seat !== last?.actor
                  ? suggested("请他评理", `你同意${last?.actor}号的判断吗？`)
                  : suggested("问依据", "你为什么盯着他？有什么证据？")}
                {stance && suggested("反问", `要是${stance}号翻了好人呢？`)}
                {suggested("对票", "你上次投了谁？")}
              </>
            )}
            {!answer && (
              <small>
                {players[seat - 1].style} · {players[seat - 1].habit}
              </small>
            )}
          </div>
        )}
        <div className={press ? "talkActions" : undefined}>
          <form
            className="talkForm"
            onSubmit={(e) => {
              e.preventDefault();
              if (speech.trim()) send("talk", speech);
            }}
          >
            <label htmlFor="talk">
              {press ? "写下问题或最后的判断" : answer ? "怎么接这句话？" : instructions[kind]}
              <small>{speech.length} / 140</small>
            </label>
            <input
              id="talk"
              placeholder={
                press
                  ? "例如「别投 3 号，改投 4 号呢？」"
                  : answer
                    ? "接话可修改，确认后才公开"
                    : "说说你的判断，例如「我怀疑 3 号」"
              }
              autoComplete="off"
              value={speech}
              disabled={busy}
              onChange={(e) => write(e.target.value)}
              maxLength={140}
            />
            <button type="submit" disabled={busy || !speech.trim()} className="goldBtn">
              结束发言
              <Icon name="arrows" size={17} />
            </button>
          </form>
          {press && (
            <button
              className="sendQuestion"
              type="button"
              disabled={busy || !speech.trim()}
              onClick={() => send(press.id, speech)}
            >
              {answer ? "继续追问" : `当面问 ${seat} 号`}
            </button>
          )}
        </div>
      </>
    );
  }
  const save = prompt.options.find((o) => o.type === "witch_save");
  const targeted = prompt.options.some((o) => o.target && o.type !== "witch_save");
  const label = (o: Option) =>
    kind === "TRANSFER_BADGE" ? (o.target ? "移交给" : "撕毁警徽") : verbs[o.type];
  return (
    <>
      {kind === "WOLF_TEAM_VOTE" && (
        <PackCouncil options={prompt.options} players={players} busy={busy} send={send} />
      )}
      {planning && plan && (
        <VoteScratchpad plan={plan} selected={chosen?.target} close={() => setPlanning(false)} />
      )}
      <div className="turnRow">
        <div>
          <strong>{plan?.runoff ? "加赛，选一名玩家" : instructions[kind]}</strong>
          {plan && (
            <button
              type="button"
              className="votePadOpen"
              aria-haspopup="dialog"
              onClick={() => setPlanning(true)}
              disabled={busy}
            >
              <Icon name="pen" size={16} /> 试排票型
            </button>
          )}
          <small>
            {plan && !plan.runoff && reply && !chosen
              ? `${statement}。你怎么选？`
              : kind === "SIGNUP"
                ? "竞选者需要发言，未参选者投票。"
                : kind === "WITCH"
                  ? (save ? "今晚 " + save.target + " 号遭到夜袭。" : "解药已用完。") +
                    (targeted ? "点头像选毒药目标。" : "毒药已用完。")
                  : chosen?.target
                    ? "已选中 " + chosen.target + " 号，再次点击可取消"
                    : "点选带标记的村民"}
          </small>
        </div>
        <div className="actionBtns">
          {prompt.options
            .filter((o) => !o.target && !councilOrder(o))
            .map((o) => (
              <button
                key={o.id}
                className={o.type === "join" ? "goldBtn" : "lineBtn"}
                disabled={busy}
                onClick={() => send(o.id)}
              >
                {label(o)}
              </button>
            ))}
          {save && (
            <button
              className="lineBtn"
              aria-pressed={chosen?.id === save.id}
              disabled={busy}
              onClick={() => setChosen(save)}
            >
              救 {save.target} 号
            </button>
          )}
          {(targeted || save) && (
            <button className="goldBtn" disabled={busy || !chosen} onClick={() => chosen && send(chosen.id)}>
              {chosen ? label(chosen) + " " + chosen.target + " 号" : "确认选择"}
            </button>
          )}
        </div>
      </div>
    </>
  );
}
