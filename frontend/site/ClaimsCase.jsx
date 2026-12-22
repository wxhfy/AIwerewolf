import { useEffect, useState } from "react";
import Shell, { Modal } from "../components/table/Shell";
import { remember } from "../components/table/model";
import { saveSession } from "../components/table/offline";
import { getViewer, prepare, startClaimsCase } from "./store";

export default function ClaimsCase() {
  const [engine, setEngine] = useState(document.documentElement.dataset.engine);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const update = () => setEngine(document.documentElement.dataset.engine);
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-engine"] });
    update();
    return () => observer.disconnect();
  }, []);
  async function enter() {
    setBusy(true);
    setError("");
    try {
      await getViewer();
      const { id, cursor } = await startClaimsCase();
      saveSession("moon.cursor." + id, cursor);
      remember({ id, mode: "play", date: Date.now(), count: 9, practice: true });
      if (location.hash === "#/case/claims") location.hash = "/table/" + id;
    } catch {
      setError("没能入座，请检查浏览器存储和网络，再试一次。");
      setBusy(false);
    }
  }
  return (
    <Shell>
      <Modal title="两位预言家" close={() => { location.hash = "/"; }}>
        <section className="villageCase claimCase">
          <h3>第一天 · 警徽才刚交出去</h3>
          <p>你是 1 号村民，没上警。你投的 5 号刚当选警长。</p>
          <blockquote><b>6 号</b> 我跳预言家。验了3号，是好人。</blockquote>
          <blockquote><b>7 号</b> 我是预言家，查杀5号。</blockquote>
          <p>8 号和 9 号都想投警长。你跟票吗？点头像当面问，再作决定。</p>
          <div className="caseActions">
            {engine === "failed" ? (
              <button className="lineBtn" onClick={prepare}>重新加载</button>
            ) : (
              <button className="goldBtn" disabled={engine !== "ready" || busy} onClick={enter}>
                {busy || engine !== "ready" ? "加载中…" : "接手 1 号"}
              </button>
            )}
          </div>
          <small>九人练习 · 同牌另存新局</small>
          {error && <p role="alert">{error}</p>}
        </section>
      </Modal>
    </Shell>
  );
}
