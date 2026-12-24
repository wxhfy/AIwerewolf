import { workspaceFetch, switchWorkspace } from "./workspace.js";
const $ = (id) => document.getElementById(id);
const make = (tag, text, cls = "") => {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  return el;
};
const names = ["推理", "欺骗", "协作", "博弈"];
const label = (n) =>
  ["v6", "v7"].includes(n) ? "策略 " + n : n.replace(/^agent:/, "");
const team = { wolf: "狼人", village: "好人" };
let status,
  selected,
  current,
  timer,
  requestId = 0;
async function api(path, data, method) {
  const res = await workspaceFetch(path, {
    method: method || (data ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const value = await res.json();
  if (!res.ok)
    throw Error(
      typeof value.detail === "string"
        ? value.detail
        : "请检查种子、名称和评分权重。",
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
      d.append(
        make(
          "small",
          "原票与改票均由 " +
            g.policy +
            " 本地策略续演，不能当作原模型的真实回答。",
        ),
      );
      row.append(d);
    } else row.append(make("small", "本轮没有生成可比较的改票分支。"));
    box.append(row);
  }
}
$("game").onchange = replay;
function render(d) {
  const index = current && current.id === d.id ? $("game").value : "0";
  current = d;
  const s = d.task.scenario;
  $("title").textContent = s.name;
  $("caption").textContent =
    (d.task.cloud ? "硅基流动" : "本机策略") +
    "　/　" +
    s.players +
    " 人局　/　" +
    s.seeds.length +
    " 副牌　/　" +
    d.time;
  $("welcome").hidden = true;
  $("results").hidden = $("exportGame").hidden = false;
  $("basis").textContent =
    "已完成 " +
    d.games.length +
    " / " +
    d.total +
    " 局，纳入 " +
    d.eligible +
    " 局。" +
    (d.eligible < 20 ? "样本较少，仅供本次对比。" : "");
  $("rules").textContent =
    (d.version === 2 ? "权重　" : "旧版包含无狼可投轮次。权重　") +
    names.map((n, i) => n + " " + s.weights[i] + "%").join("　");
  $("ranking").replaceChildren(
    ...d.rows.map((r, i) => {
      const tr = make("tr", "");
      const rank =
        r.score === null
          ? "—"
          : d.rows.findIndex((x) => x.score === r.score) + 1;
      tr.append(make("th", rank + "　" + label(r.name)));
      r.totals.forEach(([x, n]) => {
        const cell = make(
          "td",
          n ? Math.round((x * 1000) / n) / 10 + "%" : "—",
        );
        cell.append(make("small", x + " / " + n));
        tr.append(cell);
      });
      tr.append(make("td", r.score ?? "—"));
      return tr;
    }),
  );
  $("game").replaceChildren(
    ...d.games.map(
      (g, i) =>
        new Option(
          "第 " +
            (i + 1) +
            " 局 · 种子 " +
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
  $("game").value = index;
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
      const btn = make(
        "button",
        r.name + (r.version === 1 ? " · 旧版" : ""),
        r.id === selected ? "selected" : "",
      );
      btn.append(
        make("small", r.time + "　" + r.count + " / " + r.total + " 局"),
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
        (r) => r.id === selected && r.count !== current?.games.length,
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
  weights: names.map((_, i) => $("w" + i).valueAsNumber),
});
const cloud = () => $("route").value === "cloud";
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
  $("launch").disabled =
    !!status?.busy || (cloud() && !owner) || n < 2 || n > 4;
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
    $("entrants").textContent = "请在服务端配置 SILICONFLOW_API_KEY 并重启。";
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
  s.weights.forEach((v, i) => ($("w" + i).value = v));
  estimate();
};
names.forEach((n, i) => {
  const item = make("label", n),
    input = document.createElement("input");
  input.type = "number";
  input.min = 0;
  input.max = 100;
  input.value = [25, 20, 20, 35][i];
  input.required = true;
  input.id = "w" + i;
  item.append(input);
  document.querySelector(".weights").append(item);
});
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
      $("route").value = "local";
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
  $("launch").disabled = true;
  try {
    const data = await api("/arena", {
      names: entrants(),
      scenario: scenario(),
      cloud: cloud(),
      token_limit: cloud() ? Number($("limit").value) : 200000,
    });
    selected = data.id;
    current = null;
    requestId++;
    $("editor").close();
    $("results").hidden = $("exportGame").hidden = $("welcome").hidden = true;
    $("title").textContent = scenario().name;
    $("caption").textContent = "整局测评";
    await refresh();
  } catch (e) {
    warn(e);
    estimate();
  }
};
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
