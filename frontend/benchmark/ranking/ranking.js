function append(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

async function showBatches() {
  const batches = document.querySelector("#batches");
  document.querySelector("#private").hidden = false;
  try {
    const { workspaceFetch } = await import("/ui/workspace.js");
    const response = await workspaceFetch("/arena");
    if (!response.ok) throw Error();
    const { history } = await response.json();
    for (const batch of history) {
      const rows = batch.model_scores?.filter((row) =>
        Number.isFinite(row.score),
      );
      if (!rows?.length) continue;
      append(batches, "h4", batch.name + " · " + batch.time);
      const box = append(batches, "div", "");
      box.className = "scroll";
      const table = append(box, "table", "");
      const header = table.createTHead().insertRow();
      for (const label of ["模型", "综合分", "推理", "欺骗", "协作", "胜局"])
        append(header, "th", label);
      const body = table.createTBody();
      let rank = 0;
      rows.forEach(({ name, score, totals }, i) => {
        if (score !== rows[i - 1]?.score) rank = i + 1;
        const tr = body.insertRow();
        append(tr, "th", rank + " · " + name);
        append(tr, "td", score.toFixed(2));
        for (const [hits, n] of totals)
          append(tr, "td", n ? hits + "/" + n : "—");
      });
    }
    if (!batches.children.length)
      append(
        batches,
        "p",
        "最近 50 个批次暂无可计分的完整模型赛。请在整局测评中完成模型换边，并检查回执与各项指标。",
      );
  } catch {
    batches.replaceChildren();
    append(batches, "p", "读取个人成绩失败，请返回测评台确认登录状态。");
  }
}
if (document.querySelector('meta[name="workspace"]')) showBatches();
