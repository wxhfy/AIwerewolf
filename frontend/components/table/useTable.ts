import { useCallback, useEffect, useState } from "react";
import { api, Entry, historyList, post, remember, Table } from "./model";
import { chime } from "./Shell";

// 每次命令只确认版本，事件与可操作选项以同一份服务端快照为准。
async function load(id:string):Promise<Table>{
  const res = await fetch(api+"/"+id+"/stream",{cache:"no-store", signal:AbortSignal.timeout(15000)});
  if (!res.ok) throw new Error(res.status===404?"当前浏览器找不到这场对局。":"暂时无法同步牌桌，请重试。");
  const data = (await res.text()).split("\n").find(line=>line.startsWith("data: "));
  if(!data)throw new Error("未收到牌桌数据，请重试。");
  return JSON.parse(data.slice(6));
}

export function useTable(id:string) {
  const [table,setTable] = useState<Table>();
  const [cursor,seek] = useState(1);
  const [running,setRunning] = useState(true);
  const [speed,setSpeed] = useState(1);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [help,setHelp] = useState(false);
  const reload = useCallback(async (initial=false)=>{
    const next = await load(id);
    const key="moon.cursor."+id;
    if(initial){
      const saved = Number(sessionStorage.getItem(key))||1;
      seek(Math.max(1,Math.min(saved,next.events.length)));
    }
    setTable(next);
    setError("");
  },[id]);
  useEffect(()=>{
    let active=true;
    void reload(true).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[reload]);
  const event = table?.events[cursor-1];
  const atTip = !!table && cursor === table.events.length;
  const finished = !!table?.winner && atTip;
  const prompt = atTip && table?.prompt?.kind!=="CONTINUE" ? table?.prompt : null;
  const send = useCallback(async (option:string,speech="")=>{
    if(!table||busy)return;
    setBusy(true); setError("");
    try {
      await post("/"+id+"/moves",{revision:table.revision,option,speech});
      await reload();
      if(option!=="next"){ setRunning(true);chime(392); }
    }catch(e){
      setRunning(false);
      setError(e instanceof Error ? e.message : "提交失败，请同步后再试。");
    }finally{setBusy(false);}
  },[id,table,busy,reload]);
  useEffect(()=>{
    if(!table||!event)return;
    sessionStorage.setItem("moon.cursor."+id,String(cursor));
    if(finished){
      const item:Entry|undefined=historyList().find(x=>x.id===id);
      if(item&&!item.result)remember({...item,result:table.winner==="wolf"?"狼队胜":"好人胜"});
    }
  },[id,cursor,table,event,finished]);
  const step=useCallback(()=>{
    if(!table||busy)return;
    if(!atTip) seek(cursor+1);
    else if(table.prompt?.kind==="CONTINUE")void send("next");
  },[atTip,busy,cursor,send,table]);
  useEffect(()=>{
    if(!running||help||!event||busy||finished||error||prompt)return;
    const ms=event.kind==="speech"?Math.max(2200,event.text.length*105):event.kind==="vote"?560:1450;
    const timer=setTimeout(step,ms/speed);
    return ()=>clearTimeout(timer);
  },[running,help,event,busy,finished,error,prompt,step,speed]);
  return {table,cursor,seek,event,atTip,finished,prompt,running,setRunning,speed,setSpeed,send,busy,error,step,setHelp,
    sync:()=>reload().catch(e=>setError(e.message))};
}
