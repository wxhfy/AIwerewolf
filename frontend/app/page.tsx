"use client";
import { useRouter } from "next/navigation";
import { CSSProperties, useState } from "react";
import Shell, { chime, Modal } from "@/components/table/Shell";
import { Icon, Sigil } from "@/components/table/Icon";
import { Board, boards, createTable, Mode, Role, roles } from "@/components/table/model";

export default function LobbyPage() {
  const router = useRouter();
  const [board,setBoard] = useState<Board>(boards[1]);
  const [picking,setPicking] = useState(false);
  const [role,setRole] = useState<Role>();
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function start(mode:Mode){
    setBusy(true); setError(""); chime(330);
    try { router.push(await createTable(board,mode,mode === "play" ? role : undefined)); }
    catch {setError("连接牌桌失败，请检查服务后重试。"); setBusy(false);}
  }
  return <Shell>
    <main className="wrap lobbyBody">
      <section className="hero">
        <div className="kicker"><i/>WEREWOLF<i/></div>
        <h1>月下狼影</h1>
        <p>在谎言与真相之间，投出关键一票。</p>
        <div className="heroActions">
          <button className="goldBtn" disabled={busy} onClick={()=>{setError("");setPicking(true);chime();}}><Icon name="swords" size={22}/>入席对战</button>
          <button className="lineBtn" disabled={busy} onClick={()=>start("watch")}><Icon name="eye" size={22}/>{busy&&!picking ? "正在开局" : "AI 观战"}</button>
        </div>
        {error&&!picking && <p className="error" role="alert">{error}</p>}
      </section>
      <section className="boardPicker" aria-label="选择板型">
        <div className="sectionTitle"><span className="spark"/>选择板型<i/><small>本地策略 AI · 无需密钥</small></div>
        <div className="boards">
          {boards.map(b=><button key={b.count} className="board" style={{"--accent":b.color} as CSSProperties} aria-pressed={board===b} disabled={busy} onClick={()=>{ setBoard(b); setRole(undefined); chime(262+b.count*16);}}>
            <Sigil name={b.icon}/>
            <span><strong>{b.count} 人{b.name}</strong><small>{b.info}</small></span>
            {board===b&&<span className="checked"><Icon name="tick" size={13}/></span>}
          </button>)}
        </div>
      </section>
    </main>
    {picking && <Modal title={"选择身份 · "+board.count+" 人"+board.name} close={()=>{if(!busy)setPicking(false);}}>
      <p className="hint">你坐在 1 号位，其余 {board.count-1} 个席位由本地 AI 扮演。</p>
      <div className="pickRoles">
        <button aria-pressed={!role} onClick={()=>setRole(undefined)}><Sigil name="random"/>随机身份</button>
        {board.roles.map(r=><button key={r} aria-pressed={role===r} onClick={()=>{setRole(r);chime(520);}}><Sigil name={roles[r][2]}/>{roles[r][0]}</button>)}
      </div>
      <p className="roleHint">{role ? roles[role][1] : "随机抽取本局身份，开局后仅你可见自己的底牌。"}</p>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="goldBtn fill" disabled={busy} onClick={()=>start("play")}>{busy?"正在发牌…":"确认入席"}<Icon name="arrows"/></button>
    </Modal>}
  </Shell>;
}
