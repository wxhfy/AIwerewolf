import { workspaceFetch, switchWorkspace } from "./workspace.js";
import { showSkills, participantName as label } from "./skills.js";
const $ = (id) => document.getElementById(id);
const make = (tag, text, cls = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
};
const team = { wolf: "狼人", village: "好人" };
let status,
  selected,
  current,
  timer,
  requestId = 0;
async function api(path, data, method, headers = {}) {
  const res = await workspaceFetch(path, {
    method: method || (data ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(data),
  });
  const value = await res.json();
  if (!res.ok)
    throw Error(
      typeof value.detail === "string" ? value.detail : "请检查种子和名称。",
    );
  return value;
}
function warn(e) {
  $("warning").textContent = e.message;
}
let owner = false;
let account;
api("/account").then((a) => {
  account = a;
  $("who").textContent = a.name + (a.legacy ? " · 旧版" : "");
  $("claim").textContent = a.legacy ? "返回个人工作区" : "打开旧工作区";
});
$("logout").onclick = async () => {
  await api("/logout", {});
  switchWorkspace();
};
$("claim").onclick = async () => {
  try {
    await api(account.legacy ? "/personal" : "/claim", {});
    switchWorkspace();
  } catch (e) {
    $("authError").textContent = e.message;
  }
};
$("upload").onclick = async () => {
  const file = $("wasm").files[0],
    name = $("alias").value.trim();
  try {
    if (
      !file ||
      !file.name.endsWith(".wasm") ||
      !/^[a-z0-9_-]{1,32}$/.test(name)
    )
      throw Error("请填写合法模块名并选择 .wasm 文件。");
    if (
      status.local.includes("wasm:" + name) &&
      !confirm("替换同名模块并重新验证？")
    )
      return;
    const r = await workspaceFetch("/modules/" + name, {
      method: "POST",
      body: file,
    });
    if (!r.ok) throw Error((await r.json()).detail);
    $("checkStatus").textContent = "已上传，请点击验证接入。";
    $("uploadPanel").open = false;
    await refresh();
    options();
  } catch (e) {
    $("checkStatus").textContent = e.message;
  }
};
async function access() {
  owner = (await api("/access")).owner;
  $("access").textContent = owner ? "已授权" : "本机授权";
  $("authorize").hidden =
    owner || (!cloud() && !status?.local.some((n) => n.startsWith("agent:")));
  $("ownerForm").hidden = owner;
  $("session").hidden = !owner;
}
$("access").onclick = $("authorize").onclick = async () => {
  await access();
  $("authError").textContent = "";
  $("pairing").showModal();
};
$("pairing").onclose = () => {
  $("code").value = "";
};
$("unpairClose").onclick = () => $("pairing").close();
$("ownerForm").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("/access", { code: $("code").value.trim() });
    await access();
    $("pairing").close();
    if ($("editor").open) options();
  } catch (error) {
    $("authError").textContent = error.message;
  } finally {
    $("code").value = "";
  }
};
$("revoke").onclick = async () => {
  await api("/access", undefined, "DELETE");
  await access();
  $("pairing").close();
};
access();
function nav(unit) {
  $("unit").hidden = !unit;
  $("arena").hidden = unit;
  $("single").setAttribute("aria-pressed", unit);
  $("full").setAttribute("aria-pressed", !unit);
  if (!unit) refresh();
  else window.dispatchEvent(new Event("unit-refresh"));
}
$("single").onclick = () => nav(true);
$("full").onclick = () => nav(false);
function preview(r) {
  const box = make("div", "", "preview");
  const voter = make("select", ""),
    target = make("select", ""),
    desc = make("span", "");
  voter.setAttribute("aria-label", "投票人");
  target.setAttribute("aria-label", "改投对象");
  const choices = r.preview.changes;
  const text = (x) =>
    x.leaders.join("、") +
    " 号" +
    (x.leaders.length > 1 ? "并列" : "领先") +
    "（" +
    x.weight +
    " 票）";
  for (const v of Object.keys(choices))
    if (Object.keys(choices[v]).length) voter.add(new Option(v + " 号", v));
  if (!voter.length) return box;
  target.onchange = () => {
    desc.textContent =
      text(r.preview.actual) + " → " + text(choices[voter.value][target.value]);
  };
  voter.onchange = () => {
    target.replaceChildren(
      ...Object.keys(choices[voter.value]).map((t) => new Option(t + " 号", t)),
    );
    target.onchange();
  };
  voter.onchange();
  box.append("试改一票", voter, "改投", target, desc);
  return box;
}
function replay() {
  const g = current.games[Number($("game").value)];
  const box = $("replay");
  box.replaceChildren(
    make(
      "h3",
      (g.winner
        ? team[g.winner] + "胜　" + label(g.teams[g.winner])
        : "未完成") +
        " · 第 " +
        g.days +
        " 天",
    ),
  );
  box.append(
    make(
      "p",
      "狼人　" + label(g.teams.wolf) + "　　 好人　" + label(g.teams.village),
    ),
  );
  const reason = {
    all_wolves_dead: "狼人全部出局",
    wolves_reached_parity: "存活狼人数达到或超过好人数",
    all_gods_dead: "神职全部出局",
    all_villagers_dead: "平民全部出局",
    max_days_reached: "达到天数上限，未分胜负",
  }[g.end_reason];
  const size = current.task.names.length * (current.task.names.length - 1);
  const start = Math.floor(Number($("game").value) / size) * size;
  const counted = current.deal_starts?.includes(start);
  box.append(
    make(
      "p",
      (reason ? reason + " · " : "") +
        (counted ? label(g.teams[g.winner]) + " +1 分" : "本组尚未计分"),
    ),
  );
  if (g.speeches?.length) {
    const transcript = make("details", "", "guide");
    transcript.append(
      make("summary", "公开发言 · " + g.speeches.length + " 条"),
    );
    for (const item of g.speeches)
      transcript.append(
        make(
          "p",
          "第 " + item.day + " 天 · " + item.seat + " 号　" + item.text,
        ),
      );
    box.append(transcript);
  }
  for (const [name, count] of Object.entries(g.decisions || {}))
    box.append(
      make(
        "small",
        label(name) +
          " · " +
          count +
          " 次决策，" +
          g.actions[name] +
          " 个引擎动作",
      ),
    );
  for (const [name, log] of Object.entries(g.receipts || {}))
    if (log)
      box.append(
        make(
          "small",
          label(name) +
            " · " +
            log.completed +
            " 次响应 · " +
            log.tokens +
            " tokens",
        ),
      );
  if (g.issues.length)
    box.append(make("p", "该场不计分 · " + g.issues.join(" / "), "bad"));
  const seats = make("div", "", "seats");
  const roles = {
    Villager: "村民",
    Werewolf: "狼人",
    Guard: "守卫",
    Hunter: "猎人",
    Witch: "女巫",
    Seer: "预言家",
    Idiot: "白痴",
    WhiteWolfKing: "白狼王",
  };
  for (const p of g.lineup)
    seats.append(
      make("span", p.seat + " " + (roles[p.role] || p.role), p.camp),
    );
  box.append(seats);
  if (!g.rounds.length) box.append(make("p", "本场没有完成放逐投票。"));
  for (const r of g.rounds) {
    const row = make("article", "");
    row.append(
      make("b", "第 " + r.day + " 天 · " + (r.pk ? "平票加赛" : "放逐投票")),
      make("small", "好人投中狼人 " + r.hits + " / " + r.total),
    );
    row.append(
      make(
        "p",
        Object.entries(r.votes)
          .map(([a, b]) => a + " → " + b)
          .join("　　 "),
      ),
    );
    if (r.wolf_available === false)
      row.append(make("small", "本轮没有可投的狼人，不计入前三项指标。"));
    if (r.preview) row.append(preview(r));
    const c = g.branches.find((c) => c.day === r.day && c.pk === r.pk);
    if (c) {
      const d = make("details", "");
      const changes = c.village_to_wolf + c.wolf_to_village;
      d.open = changes > 0 || g.branches[0] === c;
      d.append(
        make(
          "summary",
          "如果 " +
            c.voter +
            " 号从 " +
            c.from +
            " 号改投 " +
            c.to +
            " 号　·　" +
            changes +
            " / " +
            c.runs +
            " 次胜方改变",
        ),
      );
      d.append(
        make(
          "p",
          "改票后，放逐结果改变 " +
            c.changed_exile +
            " 次，后续袭击变化累计 " +
            c.later_attack_changes +
            " 次，后续放逐变化累计 " +
            c.later_exile_changes +
            " 次。",
        ),
      );
      for (const path of c.paths)
        d.append(
          make(
            "small",
            "种子 " +
              path.seed +
              "　" +
              path.outcome
                .split("_to_")
                .map((t) => team[t] || t)
                .join(" → ") +
              "　向后推演 " +
              path.days_forward +
              " 天",
          ),
        );
      d.append(make("small", "原票与改票均由本地玩家续演，仅供复盘。"));
      row.append(d);
    } else row.append(make("small", "本轮没有生成可比较的改票分支。"));
    box.append(row);
  }
}
$("game").onchange = replay;
function scoreboard(d) {
  const box = $("verdict"),
    deals = $("deals");
  box.replaceChildren();
  deals.replaceChildren();
  const info = d.evidence;
  if (!info?.seeds) {
    box.append(
      make("h2", info ? "还没有完整的换边结果" : "历史记录 · 缺少有效战绩"),
    );
    if (info)
      box.append(
        make(
          "p",
          d.games.length < d.total
            ? "同一副牌要交换阵营打完两局，才能比较。"
            : "对局没有通过完整性检查，请查看下方复盘。",
        ),
      );
    return;
  }
  const rows = d.rows;
  if (rows.length === 2) {
    const [a, b] = rows,
      [pair] = info.pairs;
    const left = a.wins,
      right = b.wins;
    const duel = make("div", "", "duel");
    duel.append(
      make("span", label(a.name)),
      make("strong", left + " : " + right),
      make("span", label(b.name)),
    );
    const ratio = make("div", "", "splitBar");
    const fill = make("i", "");
    fill.style.width = (100 * left) / (left + right) + "%";
    ratio.append(fill);
    box.append(duel, ratio);
    const title =
      left === right
        ? "双方胜场相同"
        : label(left > right ? a.name : b.name) +
          " 多赢 " +
          Math.abs(left - right) +
          " 局";
    box.append(
      make("h2", title + (info.ranked ? "，本组优势明确" : "，暂不排名")),
    );
    box.append(
      make(
        "p",
        "共 " +
          info.seeds +
          " 副有效牌，" +
          pair.ties +
          " 副各赢一局，" +
          (pair.wins + pair.losses) +
          " 副由同一方连赢两局。",
      ),
    );
  } else {
    box.append(
      make(
        "h2",
        info.ranked ? label(rows[0].name) + " 积分第一" : "多人对战，暂不排名",
      ),
    );
    for (const r of rows)
      box.append(
        make(
          "p",
          label(r.name) +
            " · " +
            r.score +
            " 分　" +
            r.wins +
            " 胜 " +
            r.losses +
            " 负",
        ),
      );
  }
  if (!d.deal_starts?.length) return;
  deals.append(make("small", "同牌交手 · 选择比分查看这两局"));
  const strip = make("div", "", "dealList");
  const size = rows.length * (rows.length - 1);
  for (const start of d.deal_starts) {
    for (let i = start; i < start + size; i += 2) {
      const game = d.games[i],
        next = d.games[i + 1];
      const left = game.teams.wolf,
        right = game.teams.village;
      const points =
        Number(game.winner === "wolf") + Number(next.winner === "village");
      const button = make(
        "button",
        game.seed +
          " · " +
          label(left) +
          " " +
          points +
          " : " +
          (2 - points) +
          " " +
          label(right),
        "outline",
      );
      button.append(
        make(
          "small",
          points === 1
            ? team[game.winner] + "连胜 · 各得 1 分"
            : label(points === 2 ? left : right) + " 双胜",
        ),
      );
      if (points !== 1) button.classList.add("sweep");
      button.onclick = () => {
        $("game").value = i;
        replay();
        $("game").focus({ preventScroll: true });
        $("game").scrollIntoView({ block: "center" });
      };
      strip.append(button);
    }
  }
  deals.append(strip);
}
const stages = {
  running: "测评中",
  paused: "已暂停",
  interrupted: "已中断",
  blocked: "已停止",
  completed: "已出分",
  partial: "部分对局未通过",
  archived: "历史记录",
};
$("resumeMatch").onclick = async () => {
  if (!current?.resumable) return;
  if (
    current.task.cloud &&
    !confirm("继续未完成赛程？将沿用剩余用量阈值，按实际调用计费。")
  )
    return;
  $("resumeMatch").disabled = true;
  try {
    await api("/arena/" + current.id + "/resume", {});
    await refresh();
  } catch (e) {
    $("jobStatus").textContent = e.message;
  } finally {
    $("resumeMatch").disabled = false;
  }
};
function render(d) {
  const index = current && current.id === d.id ? $("game").value : "0";
  current = d;
  const s = d.task.scenario;
  $("title").textContent = s.name;
  $("caption").textContent =
    (d.task.cloud
      ? d.task.names[0].startsWith("responses:")
        ? "跨厂商模型"
        : "硅基流动"
      : "本机对战 · 不进入模型榜") +
    "　/　" +
    s.players +
    " 人局　/　" +
    s.seeds.length +
    " 副牌　/　" +
    d.time;
  $("welcome").hidden = true;
  $("results").hidden = $("exportGame").hidden = false;
  $("jobStatus").textContent = [
    stages[d.status],
    d.games.length + " / " + d.total + " 局",
    d.eligible + " 局计分",
    d.task.cloud ? d.tokens + " token" : "",
    d.error ||
      (d.inflight && d.status === "interrupted"
        ? "上次云端请求用量未知，已禁止续跑。"
        : ""),
  ]
    .filter(Boolean)
    .join(" · ");
  $("resumeMatch").hidden = !d.resumable;
  scoreboard(d);
  $("basis").textContent =
    "已完成 " +
    d.games.length +
    " / " +
    d.total +
    " 局，纳入 " +
    d.eligible +
    " 局。" +
    (d.evidence
      ? "有效种子 " + d.evidence.seeds + " 个。"
      : "旧记录缺少配对统计。") +
    (d.evidence?.ranked
      ? "本批次支持排序。"
      : "证据不足，仅展示观测值，不排位。");
  for (const pair of d.evidence?.pairs || []) {
    $("basis").append(
      make(
        "div",
        label(pair.left) +
          " 对 " +
          label(pair.right) +
          "　双胜 " +
          pair.wins +
          " · 各胜一局 " +
          pair.ties +
          " · 双负 " +
          pair.losses +
          "（狼队连胜 " +
          pair.wolf_sweeps +
          "，好人连胜 " +
          pair.village_sweeps +
          "）　校正 p = " +
          pair.adjusted_p.toFixed(4),
      ),
    );
  }
  $("skills").replaceChildren();
  showSkills($("skills"), d.skills);
  if (d.diagnostic_error)
    $("skills").textContent = "专项复盘数据异常，胜负积分已独立结算。";
  $("rules").textContent =
    "每胜一局得 1 分，负局 0 分。同牌换边各胜一局，各得 1 分。";
  $("ranking").replaceChildren(
    ...d.rows.map((r, i) => {
      const tr = make("tr", "");
      const rank =
        !d.evidence?.ranked || r.score === null
          ? "—"
          : d.rows.findIndex((x) => x.score === r.score) + 1;
      tr.append(make("th", rank + "　" + label(r.name)));
      for (const value of [
        r.wolf_wins,
        r.village_wins,
        r.wins + " 胜 " + r.losses + " 负",
        r.games ? ((100 * r.wins) / r.games).toFixed(1) + "%" : "—",
      ])
        tr.append(make("td", value));
      tr.append(make("td", r.elo ?? "—"), make("td", r.score ?? "—"));
      return tr;
    }),
  );
  $("game").replaceChildren(
    ...d.games.map(
      (g, i) =>
        new Option(
          "第 " +
            (i + 1) +
            " 局 · " +
            label(g.teams.wolf) +
            "（狼）对 " +
            label(g.teams.village) +
            " · 种子 " +
            g.seed +
            " · " +
            (g.winner ? team[g.winner] + "胜" : "未完成"),
          i,
        ),
    ),
  );
  const turns = d.games
    .flatMap((game, i) =>
      game.branches.map((c) => ({
        i,
        c,
        n: c.village_to_wolf + c.wolf_to_village,
      })),
    )
    .filter((x) => x.n > 0)
    .sort((a, b) => b.n - a.n);
  $("turns").replaceChildren();
  if (turns.length) {
    $("turns").append(make("small", "胜方发生变化的推演"));
    for (const { i, c, n } of turns.slice(0, 4)) {
      const button = make(
        "button",
        "第 " +
          (i + 1) +
          " 局 · 第 " +
          c.day +
          " 天" +
          (c.pk ? " PK" : "") +
          "　" +
          n +
          "/" +
          c.runs,
        "outline",
      );
      button.onclick = () => {
        $("game").value = i;
        replay();
        const row =
          $("replay").querySelectorAll("article")[
            d.games[i].rounds.findIndex((r) => r.day === c.day && r.pk === c.pk)
          ];
        row.querySelector("details").open = true;
        row.scrollIntoView({
          block: "center",
          behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
            ? "instant"
            : "smooth",
        });
      };
      $("turns").append(button);
    }
  }
  $("game").disabled = !d.games.length;
  if (!d.games.length) {
    $("replay").replaceChildren();
    return;
  }
  $("game").value = index || "0";
  replay();
}
async function show(id) {
  const ticket = ++requestId;
  try {
    const data = await api("/arena/" + id);
    if (ticket === requestId) {
      selected = id;
      render({ ...data, id });
      history();
    }
  } catch (e) {
    $("running").textContent = e.message;
  }
}
function history() {
  $("past").replaceChildren(
    ...status.history.map((r) => {
      const btn = make("button", r.name, r.id === selected ? "selected" : "");
      btn.append(
        make(
          "small",
          (stages[r.status] || "") +
            " · " +
            r.time +
            "　" +
            r.count +
            " / " +
            r.total +
            " 局",
        ),
      );
      btn.onclick = () => show(r.id);
      return btn;
    }),
  );
}
$("stop").onclick = async () => {
  if (!status.active) return;
  try {
    await api("/arena/" + status.active + "/stop", {});
    await refresh();
  } catch (e) {
    $("running").textContent = e.message;
  }
};
async function refresh() {
  clearTimeout(timer);
  try {
    status = await api("/arena");
    history();
    const active = status.history.find((r) => r.id === status.active);
    $("running").textContent =
      status.error ||
      (status.active
        ? "对局进行中　已完成 " + (active?.count || 0) + " 局"
        : status.busy
          ? "单步任务运行中"
          : "");
    $("stop").hidden = !status.active;
    $("stop").disabled = status.stopping;
    $("stop").textContent = status.stopping
      ? "将在本局结束后停止"
      : "本局结束后停止";
    $("matchProgress").hidden = !status.active;
    if (active) {
      $("matchProgress").max = active.total;
      $("matchProgress").value = active.count;
    } else $("matchProgress").removeAttribute("value");
    estimate();
    if (!selected && status.active) {
      selected = status.active;
      $("welcome").hidden = true;
    }
    if (!selected && status.history.length) await show(status.history[0].id);
    else if (
      selected &&
      status.history.some(
        (r) =>
          r.id === selected &&
          (r.count !== current?.games.length || r.status !== current?.status),
      )
    )
      await show(selected);
    if (status.busy) timer = setTimeout(refresh, 1300);
    else if (!current && !status.history.some((r) => r.id === selected)) {
      $("welcome").hidden = false;
      selected = null;
    }
  } catch (e) {
    $("running").textContent = e.message;
    timer = setTimeout(refresh, 4000);
  }
}
const entrants = () =>
  Array.from($("entrants").querySelectorAll(":checked"), (x) => x.value);
const scenario = () => ({
  name: $("setname").value,
  players: +$("players").value,
  seeds: $("seeds")
    .value.split(/[,，]/)
    .map((x) => (/^\d+$/.test(x.trim()) ? Number(x) : null)),
});
const cloud = () => $("route").value !== "local";
function estimate() {
  const n = entrants().length;
  const count = n * (n - 1) * scenario().seeds.length;
  $("budget").textContent =
    n +
    " 方两两换边，共 " +
    count +
    " 局。" +
    (cloud()
      ? "达到阈值后停止新请求，末次响应可能超出，按实际用量计费。"
      : "内置策略不调用模型。");
  $("autoSeeds").disabled = n < 2 || n > 4 || (cloud() && n > 3);
  if (cloud() && count > 6)
    $("budget").textContent += " 云端每批最多 6 局，请减少参赛方或牌组。";
  $("launch").disabled =
    (cloud() && count > 6) ||
    !!status?.busy ||
    (cloud() && !owner) ||
    n < 2 ||
    n > 4;
  return count;
}
function options() {
  $("limitLabel").hidden = !cloud();
  $("limit").disabled = !cloud();
  $("uploadPanel").hidden = cloud();
  $("checks").replaceChildren();
  $("authorize").hidden =
    owner || (!cloud() && !status.local.some((n) => n.startsWith("agent:")));
  if (!cloud())
    for (const name of status.local.filter(
      (n) => n.startsWith("agent:") || n.startsWith("wasm:"),
    )) {
      const pass = status.verified.includes(name);
      const btn = make(
        "button",
        label(name) + (pass ? " · 已通过换边验证" : " · 验证接入"),
        "outline",
      );
      btn.type = "button";
      btn.disabled =
        pass || (!owner && name.startsWith("agent:")) || status.busy;
      btn.onclick = async () => {
        btn.disabled = true;
        $("checkStatus").textContent = "正在以狼人和好人身份分别试跑一局…";
        try {
          await api("/agents/" + encodeURIComponent(name) + "/verify", {});
          $("checkStatus").textContent =
            "已通过双阵营试跑。可勾选该 Agent 参加测评。";
        } catch (e) {
          $("checkStatus").textContent = e.message;
        }
        await refresh();
        options();
      };
      $("checks").append(btn);
      if (name.startsWith("wasm:")) {
        const remove = make("button", "删除", "outline");
        remove.type = "button";
        remove.onclick = async () => {
          if (!confirm("删除 " + name + "？")) return;
          try {
            await api("/modules/" + name.slice(5), null, "DELETE");
            await refresh();
            options();
          } catch (e) {
            warn(e);
          }
        };
        $("checks").append(remove);
      }
    }

  $("entrants").replaceChildren(
    ...status[$("route").value].map((n) => {
      const item = make("label", ""),
        input = document.createElement("input");
      input.type = "checkbox";
      input.value = n;
      input.disabled =
        (n.startsWith("agent:") && !owner) ||
        ((n.startsWith("agent:") || n.startsWith("wasm:")) &&
          !status.verified.includes(n));
      input.checked = ["v6", "v7"].includes(n);
      item.append(input, label(n));
      return item;
    }),
  );
  if (!status[$("route").value].length)
    $("entrants").textContent =
      $("route").value === "responses"
        ? "请在本机授权后进入旧工作区，并在服务端配置 Responses 接口、凭据和模型名单。"
        : "请在服务端配置 SILICONFLOW_API_KEY 并重启。";
  estimate();
}
function sets(id = "") {
  $("sets").replaceChildren(
    new Option("自定义", ""),
    ...status.scenarios.map((s) => new Option(s.name, s.id)),
  );
  $("sets").value = id;
  $("remove").disabled = !id;
}
$("sets").onchange = () => {
  const s = status.scenarios.find((x) => x.id === $("sets").value);
  $("remove").disabled = !s;
  if (!s) return;
  $("setname").value = s.name;
  $("players").value = s.players;
  $("seeds").value = s.seeds.join(",");
  estimate();
};
$("route").onchange = options;
$("tournament").oninput = estimate;
$("new").onclick =
  $("manage").onclick =
  $("begin").onclick =
    async (e) => {
      await refresh();
      if (!status) return;
      await access();
      $("checkStatus").textContent = "";
      $("warning").textContent = "";
      $("route").value =
        e.target === $("begin")
          ? status.responses?.length
            ? "responses"
            : "cloud"
          : "local";
      sets();
      options();
      $("editor").showModal();
      if (e.target === $("manage")) $("sets").focus();
    };
$("close").onclick = () => $("editor").close();
$("save").onclick = async () => {
  if (!$("tournament").reportValidity()) return;
  try {
    const data = await api("/scenarios", scenario());
    await refresh();
    sets(data.id);
    $("warning").textContent = "已保存测评集。";
  } catch (e) {
    warn(e);
  }
};
$("remove").onclick = async () => {
  if (!confirm("删除所选测评集？已有对局将保留。")) return;
  try {
    await api("/scenarios/" + $("sets").value, null, "DELETE");
    await refresh();
    sets();
  } catch (e) {
    warn(e);
  }
};
$("tournament").onsubmit = async (e) => {
  e.preventDefault();
  if (
    cloud() &&
    !confirm(
      "开始 " +
        estimate() +
        " 局云端对战？每局会多次调用模型，按服务商实际用量计费。",
    )
  )
    return;
  await launchMatch({
    names: entrants(),
    scenario: scenario(),
    cloud: cloud(),
    token_limit: cloud() ? Number($("limit").value) : 200000,
  });
};
function drawSeeds(n) {
  const seeds = new Set();
  while (seeds.size < n)
    seeds.add(crypto.getRandomValues(new Uint32Array(1))[0] >>> 3);
  return [...seeds];
}
$("autoSeeds").onclick = () => {
  const n = entrants().length;
  if (n < 2 || n > 4) return;
  $("seeds").value = drawSeeds(
    cloud() ? Math.floor(6 / (n * (n - 1))) : 10,
  ).join(",");
  estimate();
};
$("autoDemo").onclick = () =>
  launchMatch({
    names: ["v6", "v7"],
    cloud: false,
    scenario: { players: 9, name: "九人局 · 自动测评", seeds: drawSeeds(10) },
  });
$("demoMatch").onclick = () =>
  launchMatch({
    names: ["v6", "v7"],
    cloud: false,
    scenario: { players: 7, name: "七人局 · 换边体验", seeds: [441] },
  });
async function launchMatch(task) {
  $("launch").disabled =
    $("autoDemo").disabled =
    $("demoMatch").disabled =
      true;
  try {
    const token = crypto.randomUUID().replaceAll("-", "");
    const submit = () =>
      api("/arena", task, "POST", { "Idempotency-Key": token });
    const data = await submit().catch((e) => {
      if (!(e instanceof TypeError)) throw e;
      return submit();
    });
    selected = data.id;
    current = null;
    requestId++;
    $("editor").close();
    $("results").hidden = $("exportGame").hidden = $("welcome").hidden = true;
    $("title").textContent = task.scenario.name;
    $("caption").textContent = "整局测评";
    await refresh();
  } catch (e) {
    if ($("editor").open) warn(e);
    else $("running").textContent = e.message;
    estimate();
  } finally {
    $("autoDemo").disabled = $("demoMatch").disabled = false;
  }
}
$("exportGame").onclick = () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(current, null, 2)], { type: "application/json" }),
  );
  a.download = "arena-" + selected + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
refresh();
