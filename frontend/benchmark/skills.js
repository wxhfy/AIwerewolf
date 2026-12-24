export function participantName(name) {
  if (name === "v6") return "观局派";
  if (name === "v7") return "追证派";
  return name.replace(/^(agent|responses|wasm):/, "");
}

const labels = {
  belief: "证词概率误差",
  update: "概率变化误差",
  vote: "投票胜率损失",
  persuade: "发言净引票",
  mislead: "狼指好人净引票",
  follow: "实际同票",
  coordinate: "好人指狼同票",
  plan: "原票续演净胜",
};
export function showSkills(root, skills) {
  if (!skills) return;
  function add(parent, tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  }
  const detail = add(root, "details", "");
  add(detail, "summary", "专项表现 · " + skills.seeds.length + " 个种子");
  add(
    detail,
    "p",
    "同一名模拟村民分别听取当天公开发言和移除发言者后的版本。净引票为转投目标减去转离目标，除以模拟听众次数。狼指好人只统计狼人指向好人的发言。",
  );
  add(
    detail,
    "p",
    "实际同票统计其他好人投向发言目标的比例。同票不代表发言造成了改票。原票续演净胜为同阵营原票胜改票负减去相反结果，分母是本地成对续演次数。各项不加入对战积分。",
  );
  const wrap = add(detail, "div", "");
  wrap.style.overflowX = "auto";
  const table = add(wrap, "table", "");
  const header = table.createTHead().insertRow();
  add(header, "th", "专项");
  for (const name of Object.keys(skills.counts)) add(header, "th", participantName(name));
  const body = table.createTBody();
  for (const [key, title] of Object.entries(labels)) {
    if (["belief", "update", "vote"].includes(key)) continue;
    const tr = body.insertRow();
    add(tr, "th", title);
    for (const item of Object.values(skills.counts)) {
      const [value, n] = item[key] || [0, 0];
      add(
        tr,
        "td",
        n
          ? ((100 * value) / n).toFixed(1) + "% (" + value + "/" + n + ")"
          : "—",
      );
    }
  }
  if (skills.probe) {
    add(detail, "h4", "赛前专项预测");
    add(
      detail,
      "p",
      "首份同模型冲突证词测评，每类 " +
        skills.probe.pairs +
        " 组。按误差更小者预测，用全部 10 个种子复核。任务 " +
        skills.probe.run,
    );
    if (!Object.keys(skills.probe.results).length)
      add(detail, "p", "未全部有效作答或误差相同，不预测。");
    for (const [key, item] of Object.entries(skills.probe.results))
      add(
        detail,
        "p",
        labels[key] +
          " 预测 " +
          participantName(item.pick) +
          " 占优 · 双胜 " +
          item.wins +
          "，平 " +
          item.ties +
          "，双负 " +
          item.losses,
      );
  }
  add(detail, "h4", "留出验证");
  add(
    detail,
    "p",
    "仅双参赛方满 10 个有效种子时，按前 5 个种子的各项表现分别预测，后 5 个种子换边验证。同分或缺样本不预测。各项共用验证牌组，不能当成独立证据。",
  );
  if (!Object.keys(skills.validation).length)
    add(detail, "p", "本组暂无可验证的预测。");
  for (const [key, item] of Object.entries(skills.validation))
    add(
      detail,
      "p",
      labels[key] +
        " 预测 " +
        participantName(item.pick) +
        " 占优 · 双胜 " +
        item.wins +
        "，平 " +
        item.ties +
        "，双负 " +
        item.losses,
    );
}
