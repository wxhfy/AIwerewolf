import { readSession, saveSession } from "./offline";
import { useState } from "react";
import { Option, Prompt, Role, Turn, wolf } from "./model";
import { instructions, verbs } from "./narration";
import { Icon } from "./Icon";

type Props = {
  prompt: Prompt;
  role?: Role;
  nightAction?: Turn;
  reply?: Turn;
  firstVote: boolean;
  chosen?: Option;
  setChosen: (option?: Option) => void;
  send: (id: string, speech?: string) => void;
  busy: boolean;
  draftKey: string;
};

export function TurnActions({
  prompt,
  role,
  nightAction,
  reply,
  firstVote,
  chosen,
  setChosen,
  send,
  busy,
  draftKey,
}: Props) {
  const [speech, setSpeech] = useState(() => readSession<string>(draftKey) || "");
  const kind = prompt.kind;
  if (prompt.options[0].type === "talk") {
    const canAsk = prompt.options.some((o) => o.type === "ask");
    const answer = prompt.phase === "DAY_SPEECH" ? reply : undefined;
    const seat = chosen?.target ?? answer?.actor;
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
                ? `${answer.actor} 号报票 ${answer.pledge} 号`
                : seat
                  ? `点名 ${seat} 号`
                  : "点头像问票，听完还能发言"}
            </span>
            <div>
              {canAsk && chosen?.type === "ask" && (
                <button className="askSeat" disabled={busy} onClick={() => send(chosen.id)}>
                  问 {seat} 号投谁
                </button>
              )}
              {seat && suggested("质疑", `我怀疑${seat}号。你敢把这票的理由讲明白吗？`)}
              {seat && suggested("力保", `我保${seat}号。明天要是看错了，我来解释。`)}
              {answer &&
                answer.pledge !== 1 &&
                suggested("跟票", `我跟${seat}号，今天投${answer.pledge}号。`)}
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
        <form
          className="talkForm"
          onSubmit={(e) => {
            e.preventDefault();
            if (speech.trim()) send("talk", speech);
          }}
        >
          <label htmlFor="talk">
            {answer ? "怎么接这句话？" : instructions[kind]}
            <small>{speech.length} / 140</small>
          </label>
          <input
            id="talk"
            placeholder={answer ? "接话可修改，确认后才公开" : "说说你的判断，例如「我怀疑 3 号」"}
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
      </>
    );
  }
  const save = prompt.options.find((o) => o.type === "witch_save");
  const targeted = prompt.options.some((o) => o.target && o.type !== "witch_save");
  const label = (o: Option) =>
    kind === "TRANSFER_BADGE" ? (o.target ? "移交给" : "撕毁警徽") : verbs[o.type];
  return (
    <div className="turnRow">
      <div>
        <strong>{instructions[kind]}</strong>
        <small>
          {kind === "VOTE" && firstVote && reply && !chosen
            ? `${reply.actor} 号刚才说投 ${reply.pledge} 号。你怎么选？`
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
          .filter((o) => !o.target)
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
  );
}
