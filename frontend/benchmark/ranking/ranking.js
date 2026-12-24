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
    const seriesResponse = await workspaceFetch("/series");
    if (!seriesResponse.ok) throw Error();
    const { participantName } = await import("/ui/skills.js");
    const series = await seriesResponse.json();
    for (const batch of [...series, ...history]) {
      const rows = (batch.rows ?? batch.model_scores)?.filter(
        (row) =>
          Number.isInteger(row.score) &&
          row.score === row.wins &&
          row.games > 0,
      );
      if (!rows?.length) {
        if (batch.seeds)
          append(
            batches,
            "p",
            batch.name +
              " · 已登记 " +
              batch.seeds.length +
              " 个种子，暂无可计分结果。",
          );
        continue;
      }
      append(
        batches,
        "h4",
        batch.name +
          " · " +
          (batch.seeds ? "跨批汇总" : "单批明细 · " + batch.time),
      );
      if (batch.seeds) {
        append(
          batches,
          "p",
          batch.players +
            " 人 · 每批上限 " +
            batch.limit +
            " token · 有效种子 " +
            batch.evidence.seeds +
            "/10 · 已排除重复 " +
            batch.duplicates +
            " 次，超额 " +
            batch.extra +
            " 次。",
        );
        append(batches, "p", "预定种子 " + batch.seeds.join("、"));
        for (const pair of batch.evidence.pairs)
          append(
            batches,
            "p",
            participantName(pair.left) +
              " 对 " +
              participantName(pair.right) +
              "　双胜 / 平 / 双负 " +
              [pair.wins, pair.ties, pair.losses].join("/") +
              " · 校正 p = " +
              pair.adjusted_p.toFixed(4),
          );
      }
      append(
        batches,
        "p",
        batch.evidence?.ranked ? "本系列支持排序" : "证据不足，仅展示观测值。",
      );

      const box = append(batches, "div", "");
      box.className = "scroll";
      const table = append(box, "table", "");
      table.className = "standings";
      const header = table.createTHead().insertRow();
      for (const label of [
        "模型",
        "积分",
        "组内 Elo",
        "狼人胜场",
        "好人胜场",
        "胜负",
        "胜率",
      ])
        append(header, "th", label);
      const body = table.createTBody();
      let rank = 0;
      rows.forEach(
        (
          { name, score, elo, wolf_wins, village_wins, wins, losses, games },
          i,
        ) => {
          if (score !== rows[i - 1]?.score) rank = i + 1;
          const tr = body.insertRow();
          append(
            tr,
            "th",
            batch.evidence?.ranked
              ? rank + " · " + participantName(name)
              : participantName(name),
          );
          for (const value of [
            score,
            elo ?? "—",
            wolf_wins,
            village_wins,
            wins + " 胜 " + losses + " 负",
            ((100 * wins) / games).toFixed(1) + "%",
          ])
            append(tr, "td", value);
        },
      );
    }
    if (!batches.children.length)
      append(
        batches,
        "p",
        "最近 50 个批次暂无可计分的完整模型赛。请在整局测评中完成模型换边，并检查用量回执。",
      );
  } catch {
    batches.replaceChildren();
    append(batches, "p", "读取个人成绩失败，请返回测评台确认登录状态。");
  }
}
if (document.querySelector('meta[name="workspace"]')) showBatches();
