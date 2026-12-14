"use client";

import { useParams } from "next/navigation";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Icon } from "@/components/table/Icon";
import Portrait from "@/components/table/Portrait";
import Shell from "@/components/table/Shell";
import { TurnActions } from "@/components/table/TurnActions";
import { Option, roles, Turn, wolf } from "@/components/table/model";
import { describe, phaseText } from "@/components/table/narration";
import { useTable } from "@/components/table/useTable";
import "./table.css";

export default function TablePage(){
  const {id} = useParams<{id:string}>();
  const play=useTable(id);
  const {table,event,finished,atTip,cursor,seek,prompt,send,busy,running,setRunning,step,setSpeed,speed}=play;
  const [selection, select] = useState<{revision:number; option?:Option}>();
  const [votesOnly, filter] = useState(false);
  const log=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(log.current)log.current.scrollTop=log.current.scrollHeight;
  },[cursor,votesOnly]);
  const issue=play.error && <div className="issue" role="alert">{play.error}<button className="lineBtn" onClick={play.sync}>重新同步</button><Link href="/">返回大厅</Link></div>;
  if(!table||!event)return <Shell table><main className="loading">{issue || "正在入席…"}</main></Shell>;
  const {players,events,human,winner,revision} = table;
  const chosen = selection?.revision===revision ? selection.option:undefined;
  const visible=events.slice(0,cursor);
  const dead=new Set(visible.filter(e=>e.kind==="death").map(e=>e.target));
  const sheriff=visible.filter(e=>e.kind==="badge").at(-1)?.target;
  const night=visible.filter(e=>e.kind==="night"||e.kind==="day").at(-1)?.kind==="night";
  const actor=prompt?human:event.actor;
  const phase=prompt?.phase||event.phase;
  const mine=players.find(p=>p.seat===human);
  const targetOptions=prompt?.options.filter(o=>o.target&&o.type!=="witch_save") || [];
  const phaseName=phaseText[phase] || (night?"夜间行动":"白天推理");
  const result=winner==="wolf"?"狼人阵营获胜":"好人阵营获胜";
  const summary=(e:Turn)=>describe(e,players);
  const paused=!running||!!prompt||finished;
  function fast(){
    if(atTip)step();
    else seek(events.length);
  }
  return <Shell table onHelp={play.setHelp}>
    <main className={"wrap playLayout "+(night?"byNight":"byDay")}>
      <div className="gameBar">
        <div className="phaseChip"><Icon name={night?"moon":"sun"}/><strong>第 {event.day} {night?"夜":"天"}</strong><span>{finished?"终局":phaseName}</span></div>
        <div className="gameInfo"><span>{players.length-dead.size} / {players.length} 存活</span><b>{mine?.role ? "我的身份 · "+roles[mine.role][0] : "上帝视角"}</b></div>
      </div>
      {issue}
      <div className="playGrid">
        <div className="stage">
          <div className="felt">
            <div className="ring" aria-hidden="true"/>
            <div className="seats">
              {players.map((p,i)=>{
                const angle=i*Math.PI*2/players.length;
                const option=targetOptions.find(o=>o.target===p.seat);
                const gone=dead.has(p.seat);
                const role=p.role && (!human||finished||p.seat===human||(wolf(mine?.role)&&wolf(p.role)))?p.role:undefined;
                const focused=actor===p.seat;
                return <button key={p.seat} className={["seat",focused?"acting":"",gone?"gone":"",option?"legal":"",chosen?.target===p.seat?"selected":"",wolf(role)?"red":""].join(" ")}
                  style={{left:(50-41*Math.sin(angle))+"%",top:(50+38*Math.cos(angle))+"%"}}
                  aria-label={p.seat+"号 "+p.name+(role?" "+roles[role][0]:"")+(gone?" 已出局":"")}
                  disabled={!option||busy}
                  onClick={()=>select({revision,option:chosen?.id===option?.id?undefined:option})}>
                    <span className="avatar">
                      <Portrait seat={p.seat}/>
                      <b>{p.seat}</b>
                      {sheriff===p.seat && <span className="badge" aria-label="警长"><Icon name="crown" size={18}/></span>}
                      {gone && <span className="deadTag">出局</span>}
                      {chosen?.target===p.seat && <span className="selection"><Icon name="tick" size={26}/></span>}
                    </span>
                    <strong>{p.name}</strong>
                    <small>{role?roles[role][0]: "身份未知"}</small>
                </button>;
              })}
            </div>
            <div className="announcement" key={event.seq}>
              <div className="announcer">
                <Icon name={finished?"crown":event.kind==="vote"?"vote":event.kind==="check"?"eye":night?"moon":"sun"}/>
                {finished?result:event.kind==="speech"?event.actor+" 号 "+players[event.actor!-1].name+" · "+phaseText[event.phase]:event.kind==="vote"?event.text+"投票":event.private?(human?"私人情报":"夜间行动"):"法官播报"}
              </div>
              <p>{summary(event)}</p>
            </div>
          </div>
          <div className="commandPanel">
            {finished ? <div className="turnRow">
              <div><strong>{mine? (wolf(mine.role)===(winner==="wolf")?"你赢了":"惜败") : "本局结束"}</strong><small>{result} · 全部身份已揭晓</small></div>
              <div className="actionBtns"><button className="lineBtn" onClick={()=>{seek(1);setRunning(true);}}>回看本局</button><Link href="/" className="goldBtn">再来一局</Link></div>
            </div> : prompt ? <TurnActions key={revision} prompt={prompt} chosen={chosen} setChosen={option=>select({revision,option})} send={send} busy={busy}/> :
            <div className="controls">
              <button className="roundControl" onClick={()=>setRunning(!running)} aria-label={running?"暂停":"播放"}><Icon name={running?"pause":"play"}/></button>
              <button onClick={()=>{setRunning(false);step();}} disabled={busy} aria-label="下一条"><Icon name="next"/></button>
              <button className="speed" onClick={()=>setSpeed(speed===4?1:speed*2)} aria-label="切换播放速度">{speed}×</button>
              <span className="progress"><i style={{width:(cursor/events.length*100)+"%"}}/></span>
              <button onClick={fast} className="skip" disabled={busy}><Icon name="fast" size={18}/>{busy?"同步中":atTip?"下一夜":table.prompt?.kind==="CONTINUE"?"本轮末尾":winner?"查看终局":"到我行动"}</button>
            </div>}
          </div>
        </div>
        <aside className="journal">
          <div className="logTabs">
            <button aria-pressed={!votesOnly} onClick={()=>filter(false)}>对局记录</button>
            <button aria-pressed={votesOnly} onClick={()=>filter(true)}>票型</button>
            <span className={paused?"":"live"}>{finished?"结束":prompt?"待行动":running?"播放中":"暂停"}</span>
          </div>
          <div ref={log} className="logBody">
            {visible.filter(e=>!votesOnly||e.kind==="vote").map(e=>
              <div key={e.seq} className={"line "+e.kind+(e.private?" personal":"")}>
                {e.kind==="speech" ? <><b>{e.actor} 号 {players[e.actor!-1].name}<small>{phaseText[e.phase]}</small></b><p>{e.text}</p></>
                : <>{e.kind==="vote"&&<small>第 {e.day} 天 · {e.text}</small>}{e.private&&<small>仅{human?"自己":"上帝视角"}可见</small>}{summary(e)}</>}
              </div>)}
            {votesOnly&&!visible.some(e=>e.kind==="vote")&&<div className="hint">当前还没有投票记录</div>}
          </div>
        </aside>
      </div>
    </main>
  </Shell>;
}
