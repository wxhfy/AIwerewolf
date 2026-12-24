import { workspaceFetch } from "./workspace.js";
const el = (id) => document.getElementById(id);
const node = (tag, text, cls = "") => {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = cls;
  return item;
};
const line = (label, value) => {
  const item = node("div", "", "line");
  item.append(node("span", label), node("b", value));
  return item;
};
async function request(path, body) {
  const response = await workspaceFetch(
    path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (!response.ok) {
    const detail = (await response.json()).detail;
    throw Error(
      typeof detail === "string" ? detail : "请检查任务参数或结果文件。",
    );
  }
  return response.json();
}
let state,
  records,
  selected,
  timer,
  version = 0;
const models = () =>
  Array.from(el("models").querySelectorAll(":checked"), (x) => x.value);
const cloud = () => el("mode").value === "cloud";
function estimate() {
  const n = models().length,
    size = 4 * Number(el("pairs").value);
  el("estimate").textContent = state.busy
    ? "运行中 · " + state.done + " / " + state.total
    : "每项 " +
      size +
      " 题 · " +
      (cloud()
        ? "预计提交 " + n * size + " 题，重试可能增加费用"
        : "本机计算，不调用模型");
  el("start").disabled = !n || state.busy;
  el("progress").hidden = !state.busy;
  el("progress").max = state.total || 1;
  el("progress").value = state.done;
}
function options() {
  const entries = cloud()
    ? state.cloud.map((m) => [m, m])
    : Object.entries(state.fixed);
  el("models").replaceChildren();
  if (!entries.length)
    el("models").append(
      node("small", "请在服务端配置 SILICONFLOW_API_KEY 后重启测评台。"),
    );
  for (const [key, name] of entries) {
    const label = node("label", ""),
      input = document.createElement("input");
    input.type = "checkbox";
    input.value = key;
    input.checked = ["fixed-1", "fixed-3"].includes(key);
    label.append(input, name);
    el("models").append(label);
  }
  estimate();
}
const fmt = (n, d = 2) => (n == null ? "—" : Number(n.toFixed(d)));
const rate = (x, n) => (n ? x + " / " + n : "—");
function card(r) {
  const s = r.score,
    p = r.conditions.pairs;
  const box = node("div", "", "card");
  box.append(node("strong", r.model));
  for (const [label, value, total] of [
    ["有效回答", s.answered, 4 * p],
    ["投票答对", s.vote_correct, s.votes],
    ["身份答对", s.belief_correct, s.beliefs],
  ]) {
    const bar = node("div", "", "track"),
      fill = node("i", "");
    fill.style.width = (total ? (value / total) * 100 : 0) + "%";
    bar.append(fill);
    box.append(line(label, rate(value, total)), bar);
  }
  if (r.changes) {
    box.append(
      line(
        "共同题 · 概率变化方向",
        rate(r.changes.direction, r.changes.complete),
      ),
      line("变化幅度平均绝对误差", fmt(r.changes.delta_mae, 4)),
    );
  }
  const times = r.rows.map((x) => x.ms).filter((x) => x != null);
  box.append(
    line(
      "改投 / 保持 / 推断 · 整组答对",
      [s.switch_pairs, s.hold_pairs, s.belief_pairs]
        .map((x, i) => x + "/" + (i === 2 ? p : p / 2))
        .join(" · "),
    ),
  );
  const counts = [1, 2, 3].map(
    (x) =>
      r.rows.filter(
        (row, i) => records.cases[i].kind === "vote" && row.value === x,
      ).length,
  );
  box.append(line("投给 1 / 2 / 3 号", counts.join(" · ")));
  if (times.length)
    box.append(
      line(
        "平均耗时",
        Math.round(times.reduce((a, b) => a + b, 0) / times.length) + " ms",
      ),
    );
  return box;
}
function questions(filter) {
  const { cases, records: items } = records;
  const list = el("questions");
  list.replaceChildren();
  const reason = {
    invalid: "格式无效",
    timeout: "超时",
    error: "调用失败",
    truncated: "输出截断",
  };
  const groups = cases
    .map((c, i) => {
      const vote = c.kind === "vote";
      const rows = items.map((r) => r.rows[i]);
      const wrong = (x) =>
        x.value != null &&
        Math.abs(x.value - c.answer) > (vote ? 0 : 0.001 + 1e-12);
      const flags = ["all", c.kind];
      if (rows.some(wrong)) flags.push("wrong");
      if (rows.some((x) => x.value == null)) flags.push("miss");
      if (new Set(rows.map((x) => x.value).filter((x) => x != null)).size > 1)
        flags.push("diff");
      return { c, i, rows, flags, vote, wrong };
    })
    .sort((a, b) => Number(b.vote) - Number(a.vote) || a.c.pair - b.c.pair);
  for (const button of el("tabs").children) {
    const key = button.dataset.filter;
    button.dataset.title ||= button.textContent;
    button.textContent =
      button.dataset.title +
      " " +
      groups.filter((g) => g.flags.includes(key)).length;
    button.classList.toggle("active", filter === key);
    button.setAttribute("aria-pressed", String(filter === key));
  }
  for (const { c, i, rows, flags, vote, wrong } of groups) {
    if (!flags.includes(filter)) continue;
    const show = (x) => (vote ? x + " 号" : fmt(x, 5));
    const detail = node("details", "");
    detail.append(
      node(
        "summary",
        (vote ? "投票" : "身份") +
          " · 第 " +
          (c.pair + 1) +
          " 组　题 " +
          (i + 1) +
          "　" +
          rows
            .map((x) =>
              x.value == null ? reason[x.status] : wrong(x) ? "答错" : "正确",
            )
            .join(" / "),
      ),
    );
    detail.append(
      node("p", c.prompt),
      node("b", "参考答案　" + show(c.answer)),
    );
    if (vote)
      detail.append(
        node(
          "small",
          "预期胜率　" +
            c.values.map((x, j) => j + 1 + " 号 " + fmt(x) + "%").join("　"),
        ),
      );
    else detail.append(node("small", "概率绝对误差 ≤ 0.001 判为正确"));
    rows.forEach((x, j) => {
      const loss = vote
        ? "损失 " +
          fmt(Math.max(...c.values) - c.values[x.value - 1]) +
          " 个百分点"
        : "偏差 " + fmt(Math.abs(x.value - c.answer), 5);
      detail.append(
        node(
          "small",
          items[j].model +
            "　" +
            (x.value == null
              ? reason[x.status]
              : show(x.value) + " · " + loss) +
            (x.ms == null ? "" : " · " + x.ms + " ms"),
          x.value == null || wrong(x) ? "bad" : "ok",
        ),
      );
    });
    detail.id = "case-" + i;
    list.append(detail);
  }
  if (!list.childElementCount) list.append(node("p", "此筛选下没有题目。"));
}
function display(data, id) {
  records = data;
  selected = id;
  const first = data.records[0],
    spec = first.conditions,
    shared = data.common[0];
  el("empty").hidden = true;
  el("panel").hidden = el("download").hidden = false;
  el("meta").textContent =
    (id === "merged" ? "历史对比" : id ? "本机任务" : "导入预览 · 未存档") +
    " / " +
    (first.simulated ? "固定策略 · 身份恒答 3/7" : first.provider) +
    (spec.version === 2 ? " / 冲突证词" : " / 已知事实") +
    " / 种子 " +
    spec.seed +
    " / 轮换 " +
    (spec.rotation || 0) +
    " 位";
  el("summary").replaceChildren(...data.records.map(card));
  el("common").textContent =
    "仅比较全部对象都有效作答的题。投票 " +
    shared.votes +
    " 题，身份 " +
    shared.beliefs +
    " 题。— 表示没有可比数据。";
  el("metrics").replaceChildren(
    ...data.common.map((s, i) =>
      line(
        data.records[i].model,
        "投票 " +
          rate(s.vote_correct, s.votes) +
          "　平均损失 " +
          fmt(s.loss_pp) +
          " 个百分点　身份 " +
          rate(s.belief_correct, s.beliefs) +
          "　均方误差 " +
          fmt(s.probability_mse, 5),
      ),
    ),
  );
  const votes = data.cases.filter(
    (c, i) =>
      c.kind === "vote" && data.records.every((r) => r.rows[i].status === "ok"),
  );
  el("reference").textContent = votes.length
    ? "同题基线 · 始终投给 " +
      [1, 2, 3]
        .map(
          (n) =>
            n +
            " 号命中 " +
            rate(votes.filter((c) => c.answer === n).length, votes.length),
        )
        .join("　")
    : "没有共同有效投票，无法计算固定座号基线。";
  const groups = new Map();
  data.cases.forEach((c, i) => {
    if (c.kind !== "vote") return;
    if (!groups.has(c.pair)) groups.set(c.pair, []);
    groups.get(c.pair).push(i);
  });
  const complete = [...groups.values()].filter((ids) =>
    ids.every((i) => data.records.every((r) => r.rows[i].status === "ok")),
  );
  const change = complete.filter(
    ([a, b]) => data.cases[a].answer !== data.cases[b].answer,
  ).length;
  const best = Math.max(
    ...[1, 2, 3].map((n) => votes.filter((c) => c.answer === n).length),
  );
  el("reference").append(
    node(
      "p",
      "共同完整题组中，应改票 " +
        change +
        " 组，应坚持 " +
        (complete.length - change) +
        " 组。" +
        (!change || change === complete.length
          ? "对照不完整，不能判断证据更新能力。"
          : "成对两题都答对才算通过。"),
    ),
  );
  data.common.forEach((s, i) =>
    el("reference").append(
      node(
        "div",
        data.records[i].model +
          " · 改票 " +
          rate(s.switch_pairs, change) +
          " · 坚持 " +
          rate(s.hold_pairs, complete.length - change) +
          " · 相比同题最佳固定座号 " +
          (votes.length ? s.vote_correct - best + " 题" : "—"),
      ),
    ),
  );
  const map = el("answerMap");
  const common = shared.votes + shared.beliefs;
  map.replaceChildren(
    node("h2", common + " / " + data.cases.length + " 题可以直接比较"),
  );
  map.append(
    node(
      "p",
      !common
        ? "没有共同有效答案，请先检查未完成的题。"
        : !change
          ? "缺少完整的改票题组，还看不出能否随证据调整。"
          : "共同投票 " +
            shared.votes +
            " 题，身份判断 " +
            shared.beliefs +
            " 题。",
    ),
  );
  for (const r of data.records) {
    const row = node("div", "", "answerRow");
    row.append(
      node("strong", r.model),
      node(
        "span",
        "答对 " +
          r.score.correct +
          "　答错 " +
          (r.score.answered - r.score.correct) +
          "　未完成 " +
          (r.rows.length - r.score.answered),
      ),
    );
    const cells = node("div", "", "answers");
    r.rows.forEach(({ value }, i) => {
      const c = data.cases[i],
        ok =
          value != null &&
          Math.abs(value - c.answer) <= (c.kind === "vote" ? 0 : 0.001 + 1e-12);
      const state = value == null ? "未完成" : ok ? "正确" : "错误";
      const button = node(
        "button",
        String(i + 1) + " " + (value == null ? "–" : ok ? "✓" : "×"),
        value == null ? "missing" : ok ? "right" : "wrong",
      );
      button.setAttribute(
        "aria-label",
        r.model + " 第" + (i + 1) + "题 " + state,
      );
      button.onclick = () => {
        questions("all");
        const item = el("case-" + i);
        item.open = true;
        item.querySelector("summary").focus({ preventScroll: true });
        item.scrollIntoView({ block: "center" });
      };
      cells.append(button);
    });
    row.append(cells);
    map.append(row);
  }
  map.append(node("small", "点题号看答案　✓ 正确　× 错误　– 未完成"));
  questions("all");
  historyList();
}
function error(e) {
  el("notice").textContent = e.message;
}
async function openRun(id) {
  const token = ++version;
  try {
    const data = await request("/runs/" + id);
    if (token === version) {
      el("notice").textContent = "";
      display(data, id);
    }
  } catch (e) {
    error(e);
  }
}
const chosen = new Set();
el("merge").onclick = async () => {
  const token = ++version;
  try {
    const runs = await Promise.all(
      [...chosen].map((id) => request("/runs/" + id)),
    );
    const data = await request(
      "/import",
      runs.flatMap((r) => r.records),
    );
    if (token === version) {
      el("notice").textContent = "";
      display(data, "merged");
    }
  } catch (e) {
    error(e);
  }
};
function historyList() {
  for (const id of chosen)
    if (!state.runs.some((r) => r.id === id)) chosen.delete(id);
  el("merge").disabled = chosen.size < 2;
  el("history").replaceChildren(
    ...state.runs.map((r) => {
      const btn = node(
        "button",
        r.time + " · " + r.models.join(" / "),
        selected === r.id ? "current" : "",
      );
      btn.onclick = () => openRun(r.id);
      const row = node("div", "", "historyItem");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = chosen.has(r.id);
      check.setAttribute("aria-label", "选择 " + btn.textContent);
      check.onchange = () => {
        if (check.checked) chosen.add(r.id);
        else chosen.delete(r.id);
        el("merge").disabled = chosen.size < 2;
      };
      row.append(check, btn);
      return row;
    }),
  );
  if (!state.runs.length) el("history").textContent = "暂无任务";
}
async function sync(token) {
  clearTimeout(timer);
  try {
    const initial = !state;
    state = await request("/state");
    if (initial) options();
    historyList();
    estimate();
    if (state.busy) timer = setTimeout(() => sync(token), 900);
    else if (state.error) error(Error(state.error));
    else if (token === version && state.latest) await openRun(state.latest);
    else if (initial && state.runs.length) await openRun(state.runs[0].id);
  } catch (e) {
    error(e);
    timer = setTimeout(() => sync(token), 3000);
  }
}
el("task").onsubmit = async (event) => {
  event.preventDefault();
  const task = {
    models: models(),
    seed: Number(el("seed").value),
    pairs: Number(el("pairs").value),
    conflict: el("family").value === "conflict",
    rotation: Number(el("rotation").value),
  };
  if (
    cloud() &&
    !confirm(
      "将向硅基流动发送 " +
        4 * task.pairs * task.models.length +
        " 道题，可能产生费用。继续吗？",
    )
  )
    return;
  el("start").disabled = true;
  el("notice").textContent = "";
  const token = ++version;
  try {
    await request("/runs", task);
  } catch (e) {
    error(e);
    version++;
  }
  await sync(token);
};
el("mode").onchange = options;
el("models").onchange = el("pairs").onchange = estimate;
el("tabs").onclick = (e) => {
  if (e.target.dataset.filter) questions(e.target.dataset.filter);
};
el("load").onclick = () => el("files").click();
el("files").onchange = async (event) => {
  const files = Array.from(event.target.files);
  event.target.value = "";
  if (!files.length) return;
  const token = ++version;
  try {
    if (files.reduce((n, f) => n + f.size, 0) > 2000000)
      throw Error("文件合计不能超过 2 MB。");
    const data = await request(
      "/import",
      (
        await Promise.all(files.map(async (f) => JSON.parse(await f.text())))
      ).flat(),
    );
    if (token === version) {
      el("notice").textContent = "";
      display(data, null);
    }
  } catch (e) {
    error(e instanceof SyntaxError ? Error("无法解析 JSON 文件。") : e);
  }
};
el("download").onclick = () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(records.records, null, 2)], {
      type: "application/json",
    }),
  );
  link.download = "benchmark-" + records.records[0].conditions.seed + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};
sync(version);
window.addEventListener("unit-refresh", () => {
  if (!timer || !state?.busy) sync(-1);
});
