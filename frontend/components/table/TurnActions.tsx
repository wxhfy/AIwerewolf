import { readSession, saveSession } from "./offline";
import { useState } from "react";
import { Option, Prompt } from "./model";
import { instructions, verbs } from "./narration";
import { Icon } from "./Icon";

type Props = {
  prompt: Prompt;
  chosen?: Option;
  setChosen: (option?: Option) => void;
  send: (id: string, speech?: string) => void;
  busy: boolean;
  draftKey: string;
};

export function TurnActions({ prompt, chosen, setChosen, send, busy, draftKey }: Props) {
  const [speech, setSpeech] = useState(() => readSession<string>(draftKey) || "");
  const kind = prompt.kind;
  if (prompt.options[0].type === "talk") {
    return (
      <form
        className="talkForm"
        onSubmit={(e) => {
          e.preventDefault();
          if (speech.trim()) send("talk", speech);
        }}
      >
        <label htmlFor="talk">
          {instructions[kind]}
          <small>{speech.length} / 140</small>
        </label>
        <input
          id="talk"
          placeholder="说说你的判断，例如「我怀疑 3 号」"
          autoComplete="off"
          value={speech}
          disabled={busy}
          onChange={(e) => {
            setSpeech(e.target.value);
            saveSession(draftKey, e.target.value);
          }}
          maxLength={140}
        />
        <button type="submit" disabled={busy || !speech.trim()} className="goldBtn">
          结束发言
          <Icon name="arrows" size={17} />
        </button>
      </form>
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
          {kind === "SIGNUP"
            ? "竞选者需要发言，未参选者投票。"
            : kind === "WITCH"
              ? (save ? "今晚 " + save.target + " 号遭到夜袭。" : "解药已用完。") +
                (targeted ? "点头像选毒药目标。" : "毒药已用完。")
              : chosen?.target
                ? "已选中 " + chosen.target + " 号，再次点击可取消"
                : "点选红圈标出的头像"}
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
