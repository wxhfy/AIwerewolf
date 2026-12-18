"use client";
import { browserOnly, modelOpponentAvailable, waitForTable } from "@/components/table/transport";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import VillageCases from "@/components/table/VillageCases";
import RoleBook from "@/components/table/RoleBook";
import VillageTitle from "@/components/table/VillageTitle";
import Shell, { chime, Modal } from "@/components/table/Shell";
import { Icon, Sigil } from "@/components/table/Icon";
import { Board, boards, createTable, Mode, Role, roles, TableError } from "@/components/table/model";

export default function LobbyPage() {
  const router = useRouter();
  const [board, setBoard] = useState<Board>(boards[1]);
  const [puzzle, setPuzzle] = useState(false);
  const [book, setBook] = useState(false);
  const [picking, setPicking] = useState(false);
  const [modelAvailable, setModelAvailable] = useState(false);
  const [invite, setInvite] = useState(false);
  const [role, setRole] = useState<Role>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const starter = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!picking || browserOnly) return;
    let active = true;
    void modelOpponentAvailable().then((enabled) => {
      if (active) setModelAvailable(enabled);
    });
    return () => {
      active = false;
    };
  }, [picking]);
  useEffect(() => {
    // The button was disabled while the waiting dialog was open.
    if (!busy && starter.current) {
      starter.current.focus();
      starter.current = null;
    }
  }, [busy]);
  async function start(mode: Mode, trigger: HTMLButtonElement) {
    starter.current = trigger;
    setBusy(true);
    setError("");
    chime(330);
    try {
      if (!(await waitForTable())) {
        setBusy(false);
        return;
      }
      router.push(await createTable(board, mode, mode === "play" ? role : undefined, modelAvailable && invite));
    } catch (e) {
      setError(e instanceof TableError ? e.message : "连接牌桌失败，请检查服务后重试。");
      setBusy(false);
    }
  }
  return (
    <Shell>
      <main className="wrap lobbyBody">
        <section className="menu">
          <VillageTitle />
          <div className="boards" role="group" aria-label="选择人数">
            {boards.map((b, i) => (
              <button
                key={b.count}
                aria-label={b.count + " 人" + b.name}
                aria-pressed={board === b}
                disabled={busy}
                onClick={() => {
                  setBoard(b);
                  setRole(undefined);
                  chime(262 + b.count * 16);
                }}
              >
                {["八人", "九人", "十人", "十二人"][i]}
              </button>
            ))}
          </div>
          <div className="lineup" key={board.count} aria-live="polite">
            <strong>{board.name}</strong>
            <span>{board.info}</span>
            <p>
              {board.roles
                .filter((r) => r !== "Villager" && r !== "Werewolf")
                .map((r) => roles[r][0])
                .join("　")}
            </p>
          </div>
          <div className="heroActions">
            <button
              className="goldBtn"
              disabled={busy}
              onClick={() => {
                setError("");
                setPicking(true);
                chime();
              }}
            >
              入座
            </button>
            <button className="lineBtn" disabled={busy} onClick={(event) => start("watch", event.currentTarget)}>
              {busy && !picking ? "开局中" : "旁观"}
            </button>
          </div>
          <div className="villageLinks">
            <button disabled={busy} onClick={() => setBook(true)}>
              <Icon name="book" size={18} />角色图鉴
            </button>
            <button disabled={busy} onClick={() => setPuzzle(true)}>
              <Icon name="pen" size={18} />村口推理
            </button>
            {browserOnly && (
              <button disabled={busy} onClick={() => window.dispatchEvent(new Event("moon-lanterns"))}>
                <Icon name="moon" size={18} />追狼灯阵
              </button>
            )}
          </div>
          {browserOnly && (
            <p className="siteNote">
              <span>单机版 · 存档留在本浏览器</span>
              <a href="https://github.com/wxhfy/AIwerewolf" target="_blank" rel="noreferrer">
                项目主页 ↗
              </a>
            </p>
          )}
          {error && !picking && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </section>
      </main>
      {puzzle && <VillageCases close={() => setPuzzle(false)} />}
      {book && (
        <RoleBook
          close={() => setBook(false)}
          onChoose={(chosen, available) => {
            setBoard(available);
            setRole(chosen);
            setError("");
            setBook(false);
            setPicking(true);
          }}
        />
      )}
      {picking && (
        <Modal
          title={"选择身份　" + board.count + " 人" + board.name}
          close={() => {
            if (busy) return;
            setPicking(false);
            setInvite(false);
            setModelAvailable(false);
          }}
        >
          <div className="pickContent">
            <p className="hint">你坐 1 号位。白天点头像问票，听完再决定信谁。</p>
            <div className="pickRoles">
              <button disabled={busy} aria-pressed={!role} onClick={() => setRole(undefined)}>
                <Sigil name="random" />
                随机身份
              </button>
              {board.roles.map((r) => (
                <button
                  key={r}
                  disabled={busy}
                  aria-pressed={role === r}
                  onClick={() => {
                    setRole(r);
                    chime(520);
                  }}
                >
                  <Sigil name={roles[r][2]} />
                  {roles[r][0]}
                </button>
              ))}
            </div>
            <p className="roleHint">{role ? roles[role][1] : "身份随机分配。狼队可以互认，其他人各自保密。"}</p>
          </div>
          <div>
            {modelAvailable && (
              <label className="inviteModel">
                <input
                  type="checkbox"
                  checked={invite}
                  disabled={busy}
                  onChange={(e) => setInvite(e.target.checked)}
                />
                <span>
                  <strong>邀请一位模型玩家</strong>
                  <small>
                    你的发言会交给模型处理，可能使用云端服务。模型参与讨论和投票，超时由本地接管。其余 {board.count - 2} 席由本地操控。
                  </small>
                </span>
              </label>
            )}
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <button className="goldBtn fill" disabled={busy} onClick={(event) => start("play", event.currentTarget)}>
              {busy ? "正在发牌…" : "确认入座"}
              <Icon name="arrows" />
            </button>
          </div>
        </Modal>
      )}
    </Shell>
  );
}
