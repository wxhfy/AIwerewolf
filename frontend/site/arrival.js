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
  let score = 0, best = 0, target = Math.floor(Math.random() * 5);
  const buttons = Array.from({ length: 5 }, (_, i) => {
    const node = document.getElementById("lantern").content.firstElementChild.cloneNode(true);
    node.dataset.key = i + 1;
    node.onclick = () => {
      if (i !== target) {
        score = 0;
        streak.textContent = "再试试，找那盏红灯 · 最佳 " + best;
        return;
      }
      score++;
      best = Math.max(score, best);
      target = (target + 1 + Math.floor(Math.random() * 4)) % 5;
      streak.textContent = (score % 5 === 0 ? "满街灯火！" : "") + "连中 " + score + " 盏 · 最佳 " + best;
      paint();
    };
    lights.appendChild(node);
    return node;
  });
  function paint() {
    buttons.forEach((button, i) => {
      button.toggleAttribute("data-lit", i === target);
      button.setAttribute("aria-label", (i + 1) + " 号灯" + (i === target ? "，已点亮" : ""));
    });
  }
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
  let mounted = false, ready = false, interrupted = false, cancel;
  function close() {
    panel.close();
    cancel = undefined;
  }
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
      if (interrupted || ready || location.hash || navigator.serviceWorker?.controller) close();
    },
    update(state) {
      ready = state === "ready";
      interrupted = state === "failed";
      if (ready) {
        complete("rules");
        if (mounted) close();
        return;
      }
      if (!mounted && !retry.hidden) return;
      if (state === "failed") {
        cancel?.();
        if (mounted) close();
        else text.textContent = "加载中断，请重试";
        return;
      }
    },
    queue(onCancel) {
      cancel = onCancel;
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
  const deadline = setTimeout(window.arrival.failed, 45000);
  const title = new Image();
  title.src = "./moon/title.webp";
  title.decode().then(() => {
    document.documentElement.style.setProperty("--village-title", 'url("./moon/title.webp")');
  }).catch(() => {}); // The inline title remains legible offline.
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
