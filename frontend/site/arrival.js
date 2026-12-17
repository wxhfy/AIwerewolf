// Inline this tiny game so it works before the app, CSS, artwork or rules arrives.
(() => {
  const panel = document.getElementById("arrival");
  const lights = document.getElementById("lights");
  const streak = document.getElementById("streak");
  const text = document.getElementById("arrivalText");
  const percent = document.getElementById("percent");
  const bar = panel.querySelector("progress");
  const retry = panel.querySelector("#reload");
  const leave = panel.querySelector("#leave");
  const reward = panel.querySelector("#caseReward");
  const trail = document.getElementById("trail");
  let score = 0, best = 0, origin = Math.floor(Math.random() * 5), target;
  let playing = false;
  const buttons = Array.from({ length: 5 }, (_, i) => {
    const node = document.getElementById("lantern").content.firstElementChild.cloneNode(true);
    node.dataset.key = i + 1;
    node.onclick = () => {
      playing = true;
      if (i !== target) {
        score = 0;
        streak.textContent = "狼躲在 " + (target + 1) + " 号灯 · 最佳 " + best;
      } else {
        score++;
        best = Math.max(score, best);
        streak.textContent = (score % 5 === 0 ? "守村成功！" : "") + "连中 " + score + " 盏 · 最佳 " + best;
      }
      origin = (origin + 1 + Math.floor(Math.random() * 4)) % 5;
      paint();
    };
    lights.appendChild(node);
    return node;
  });
  function paint() {
    reward.hidden = best < 5 || !mounted || !!cancel || !playing;
    target = origin;
    const start = document.createElement("span");
    start.className = "origin";
    start.textContent = "红灯起点 " + (origin + 1) + " 号。";
    trail.replaceChildren(start);
    if (!score) trail.append("第一夜 · 点红灯，或按数字 1–5");
    for (let i = 0; i < Math.min(score, 5); i++) {
      const distance = 1 + Math.floor(Math.random() * (score >= 3 ? 3 : 2));
      const left = Math.random() < .5;
      const clue = document.createElement("b");
      clue.textContent = (left ? "左" : "右") + distance;
      trail.appendChild(clue);
      target = (target + (left ? -distance : distance) + 5) % 5;
    }
    buttons.forEach((button, i) => {
      button.toggleAttribute("data-lit", i === origin);
      button.setAttribute("aria-label", (i + 1) + " 号灯" + (i === origin ? "，红灯起点" : ""));
    });
  }
  let mounted = false, ready = false, interrupted = false, cancel;
  paint();
  panel.addEventListener("keydown", event => {
    if (!event.repeat && !event.ctrlKey && !event.metaKey && !event.altKey && /^[1-5]$/.test(event.key))
      buttons[Number(event.key) - 1].click();
  });
  panel.addEventListener("cancel", event => {
    event.preventDefault();
    if (!leave.hidden) leave.click();
  });
  panel.showModal();
  function close() {
    panel.close();
    playing = false;
    reward.hidden = true;
    cancel = undefined;
  }
  function enter() {
    if (!panel.open || !playing || cancel) return close();
    text.textContent = "月隐村已就绪";
    leave.textContent = "进入月隐村";
  }
  window.addEventListener("moon-lanterns", () => {
    if (panel.open || cancel) return;
    playing = true;
    reward.hidden = best < 5;
    leave.textContent = "先逛大厅";
    if (interrupted) {
      text.textContent = "规则加载中断，请回大厅重新入座";
      bar.hidden = true;
      percent.hidden = true;
    }
    panel.showModal();
    if (ready) enter();
  });
  reward.onclick = () => {
    if (cancel || !mounted) return;
    close();
    location.hash = "/demo/replay";
  };
  leave.onclick = () => {
    cancel?.();
    close();
  };
  // Four observable milestones, independent of estimated connection speed.
  const finished = new Set();
  function complete(step) {
    finished.add(step);
    bar.max = 4;
    bar.value = finished.size;
    const progress = 100 * bar.position + "%";
    percent.textContent = progress;
    document.documentElement.style.setProperty("--loaded", progress);
  }
  complete("lanterns");
  window.arrival = {
    mounted() {
      mounted = true;
      complete("lobby");
      clearTimeout(deadline);
      retry.hidden = true;
      text.textContent = "加载中";
      bar.hidden = false;
      leave.hidden = false;
      reward.hidden = best < 5 || !playing;
      if (ready) enter();
      else if (interrupted || location.hash || (!playing && navigator.serviceWorker?.controller)) close();
    },
    update(state) {
      ready = state === "ready";
      interrupted = state === "failed";
      if (ready) {
        complete("rules");
        if (mounted) enter();
        return;
      }
      if (!mounted && !retry.hidden) return;
      if (state === "loading") {
        if (finished.delete("rules")) complete("lanterns");
        text.textContent = "加载中";
        bar.hidden = false;
        percent.hidden = false;
      }
      if (state === "failed") {
        cancel?.();
        if (mounted) close();
        else text.textContent = "加载中断，请重试";
        return;
      }
    },
    queue(onCancel) {
      cancel = onCancel;
      reward.hidden = true;
      leave.textContent = "取消等待";
      panel.showModal();
    },
    failed() {
      bar.hidden = true;
      percent.textContent = "";
      retry.hidden = false;
      text.textContent = "加载失败，请检查网络";
    }
  };
  // Slow connections can still be receiving the app. Only onerror confirms failure.
  const deadline = setTimeout(() => { retry.hidden = false; }, 45000);
  window.villageStyle = new Promise(resolve => {
    const sheet = document.createElement("link");
    sheet.rel = "stylesheet";
    sheet.href = "./game.css";
    sheet.onload = () => { complete("styles"); resolve(); };
    sheet.onerror = window.arrival.failed;
    document.head.appendChild(sheet);
  });
  // Overlap engine startup with the app download. Keep only the newest status
  // until the store takes ownership, even if the script is delayed for minutes.
  try {
    const worker = new Worker("./worker.js");
    const early = window.earlyEngine = { worker };
    worker.onmessage = ({ data }) => {
      early.data = data;
      if (data.ready) complete("rules");
    };
    worker.onerror = () => { early.data = { error: true }; };
  } catch {
    // The store will surface a worker creation error with the normal retry UI.
  }
})();
