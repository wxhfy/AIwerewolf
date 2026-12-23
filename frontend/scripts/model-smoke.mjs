// Run only against an isolated local stack with fake Match and Analysis workers.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseURL = process.env.WEB;
assert(
    baseURL && new URL(baseURL).hostname === "127.0.0.1" && process.env.EXERCISE === "fake",
    "Set WEB and EXERCISE=fake for an isolated local exercise stack",
);
const browser = await chromium.launch();
try {
    const ctx = await browser.newContext({ baseURL, viewport: { width: 1440, height: 900 } });
    const other = await browser.newContext({ baseURL });
    const page = await ctx.newPage();
    const errors = [];
    const seen = [];
    // Drop one real incremental frame. The next must trigger full recovery from the last good cursor.
    await page.addInitScript(() => {
        const listen = EventSource.prototype.addEventListener;
        EventSource.prototype.addEventListener = function (type, handler, ...rest) {
            if (type !== "delta") return listen.call(this, type, handler, ...rest);
            return listen.call(this, type, (event) => {
                if (!window.missedSeq) {
                    window.missedSeq = Number(event.lastEventId);
                    return;
                }
                handler(event);
            }, ...rest);
        };
    });
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (r) => {
        if (r.resourceType() === "eventsource") seen.push(r.url());
    });
    const me = async (context) => (await (await context.request.get("/api/v1/me")).json()).user_id;
    const viewer = await me(ctx);
    assert(viewer && viewer !== (await me(other)));
    const click = (name) => page.getByRole("button", { name, exact: true }).click();
    const health = await ctx.request.get("/api/health");
    assert.equal((await health.json()).checks.llm_provider, "fake");
    await page.goto("/arena?lang=zh", { waitUntil: "networkidle" });
    await page.evaluate(() =>
        localStorage.setItem(
            "gameSettings",
            JSON.stringify({
                language: "zh",
                modelProvider: "siliconflow",
                seed: 12,
            }),
        ),
    );
    await page.reload({ waitUntil: "networkidle" });
    await page.getByText("本地模拟模型", { exact: true }).waitFor();
    await page.getByTestId("open-settings-button").click();
    // This deterministic exercise must reach daytime to cover the replay transition.
    const seed = 18;
    await page.getByRole("spinbutton").fill(String(seed));
    await click("保存");
    assert.equal(
        await page.evaluate(() => JSON.parse(localStorage.getItem("gameSettings")).modelProvider),
        "siliconflow",
    );
    await click("8");
    assert.doesNotMatch(await page.locator(".arenaSetup").innerText(), /仅有一名普通村民/);
    await click("7");
    assert.match(await page.locator(".arenaSetup").innerText(), /仅有一名普通村民/);
    const created = page.waitForResponse(
        (r) => r.url().endsWith("/api/rooms") && r.request().method() === "POST",
    );
    const prepared = page.waitForResponse((r) => r.url().includes("/prepare?"));
    await click("开始 AI 对局");
    const response = await created;
    assert.equal(response.request().postDataJSON().seed, seed);
    assert.equal(
        response.request().postDataJSON().llm_config,
        undefined,
        "演练环境不应带入浏览器保存的外部模型",
    );
    const room = (await response.json()).id;
    const route = "/api/rooms/" + room;
    const match = (await (await prepared).json()).id;
    assert(match);
    const path = "/room/" + room + "/play?mode=ai";
    await page.getByRole("dialog").waitFor();
    assert.equal(await page.getByRole("dialog").locator("img").count(), 7);
    await click("确认开始");
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 7);
    await page.locator(".sceneChange[data-phase=night][open]").waitFor({ timeout: 60000 });
    await click("跳过动画");
    await click("暂停");
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    const projection = "moon.projection.room." + room;
    await page.waitForFunction((k) => JSON.parse(sessionStorage.getItem(k))?.winner, projection, {
        timeout: 120000,
    });
    const missed = await page.evaluate(() => window.missedSeq);
    assert(missed > 1);
    const streams = seen.filter((url) => url.includes("/matches/" + match + "/stream")).map((url) => new URL(url));
    assert(streams.some(({ searchParams: p }) => p.get("delta") === "true"));
    assert(streams.some(({ searchParams: p }) => !p.has("delta") && Number(p.get("after_seq")) === missed - 1));
    const restored = await page.evaluate((key) => JSON.parse(sessionStorage.getItem(key)), projection);
    assert(restored.events.some((event) => event.kind === "day"), "演练种子须包含白天，才能验证日夜回放");
    const complete = await ctx.request.get(route + "/snapshot?show_private=true&table=true");
    assert.deepEqual(restored, await complete.json(), "缺帧重连后须与服务端完整牌桌相同");

    await ctx.setOffline(true);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(".offlineNotice").waitFor();
    assert.equal(await page.locator(".seat").count(), 7);
    const faces = page.locator(".seat img.face");
    await faces.first().waitFor();
    assert.equal(await faces.count(), 7);
    await faces.evaluateAll((images) => Promise.all(images.map((image) => image.decode())));
    // Connectivity may return before the room API does. Do not require a second online event.
    let interrupted = 0;
    await page.route("**/api/rooms/*/control-status", async (request) => {
        if (!interrupted++) return request.abort("failed");
        await request.continue();
    });
    await ctx.setOffline(false);
    await page.locator(".offlineNotice").waitFor({ state: "hidden" });
    assert(interrupted >= 2);
    await page.keyboard.press("Escape");
    await click("终局");
    await page.locator(".sceneChange[data-phase=end][open]").waitFor();
    await page.keyboard.press("Escape");
    await page.locator(".ending").waitFor();
    const seat = page.getByTestId("seat-score-1");
    await seat.getByText("玩家 1", { exact: true }).waitFor({ timeout: 60000 });
    const statusPath = "/api/games/" + match + "/reviews/status";
    const saved = await (await ctx.request.get(statusPath)).json();
    assert.equal(saved.playerScores.length, 7);
    assert.equal(saved.scoreVersion, "v5-action-evidence");
    assert.match(await page.locator(".matchScores [role=status]").innerText(), /评分版本 v5-action-evidence/);
    for (const row of saved.playerScores) {
        const label = page.getByTestId("seat-score-" + row.seat).locator("b");
        assert.equal(await label.innerText(), "玩家 " + row.seat);
    }
    const firstPlayer = saved.playerScores.find((row) => row.seat === 1);
    assert(firstPlayer?.isAi && Number.isFinite(firstPlayer.score));
    const firstScore = firstPlayer.score.toFixed(1);
    assert.equal(await seat.locator("strong").innerText(), firstScore + " 分");
    assert((await seat.innerText()).includes(firstPlayer.name));
    await page.getByText("模拟局 · 评分仅供演练。", { exact: true }).waitFor();
    assert.equal(await me(ctx), viewer);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator(".ending").waitFor();
    await page.keyboard.press("Escape");
    await page.getByTestId("seat-score-1").getByText(firstScore, { exact: false }).waitFor();
    for (const url of [
        statusPath,
        route + "/snapshot",
        "/api/v1/matches/" + match + "/analysis",
        "/api/matches/" + match + "/stream",
        "/api/games/" + match + "/reviews/html",
        "/api/replay/" + match + ".json",
    ]) {
        assert.equal((await other.request.get(url)).status(), 404, url);
    }
    const foreign = await other.newPage();
    await foreign.goto(path);
    await foreign.getByText(/当前访客找不到/).waitFor();
    assert.equal(await foreign.locator(".seat").count(), 0);
    const event = page.waitForEvent("download");
    await page.getByText("导出对局记录", { exact: true }).click();
    const file = await event;
    assert.equal(await file.failure(), null);
    await click("回看本局");
    await click("跳过动画");
    await click("暂停");
    await click("下一节");
    await page.locator(".sceneChange[data-phase=day][open]").waitFor();
    await page.keyboard.press("Escape");
    await click("终局");
    await click("跳过动画");
    await page.getByText("查看复盘", { exact: true }).click();
    const doc = page.frameLocator("iframe");
    await doc.locator(".report").waitFor({ timeout: 60000 });
    assert.equal(await doc.locator(".sb-row").count(), 7);
    assert.equal(await doc.locator(".pc-name").count(), 7);
    const reportRow = doc.locator('.sb-row:has(.sb-seat:text-is("玩家 1"))');
    assert.equal(await reportRow.locator(".sb-name").innerText(), firstPlayer.name);
    const reportScore = reportRow.locator(".sb-score");
    assert.equal(await reportScore.innerText(), firstScore);
    const brief = await ctx.newPage();
    await brief.route("**/reviews/status**", (route) => route.fulfill({
        json: { ...saved, status: "ready", publishAllowed: false, grade: "needs_revision", hasHtml: false },
    }));
    await brief.goto(page.url(), { waitUntil: "networkidle" });
    await brief.getByText(/本局复盘未通过发布审核/).waitFor({ timeout: 8000 });
    await brief.close();
    const audit = await (await ctx.request.get("/api/v1/matches/" + match + "/analysis")).json();
    assert.equal(audit.job.status, "completed");
    const phases = Object.values(audit.debate_phases);
    assert.equal(phases.reduce((n, row) => n + row.skill_loads, 0), audit.debate_quality.challenge_skill_loads);
    assert.equal(phases.reduce((n, row) => n + row.scored_turns, 0), audit.debate_quality.scored_turns);
    const speech = audit.debate_phases.DAY_SPEECH;
    assert(speech.speech_turns > 0);
    // The fake client submits directly and never requests the optional challenge skill.
    assert.equal(speech.skill_loads, 0);
    await page.getByText("按阶段查看对质", { exact: true }).click();
    const discussion = page.getByRole("row", { name: /白天讨论/ });
    assert.deepEqual(await discussion.locator("td").allTextContents(), [
        String(speech.speech_turns),
        String(speech.skill_loads),
        String(speech.challenges),
        String(speech.replies),
        speech.mean_dialogue_score?.toFixed(2) ?? "—",
        speech.evidence_checked ? `${speech.evidence_passed}/${speech.evidence_checked}` : "—",
    ]);
    assert.equal(audit.trace_gaps, 0);
    assert.equal(audit.learning_status, "blocked");
    assert.equal(audit.learning_block_reason, "simulated_model");
    assert.deepEqual(audit.strategy_counts, {});
    assert.equal(audit.decision_count, audit.evaluated_decision_count);
    assert(audit.decision_count > 0);
    // One failed data source must not erase the available model results.
    await page.setViewportSize({ width: 320, height: 860 });
    await page.route("**/api/metrics/aggregate**", (route) => route.fulfill({ status: 503, json: {} }));
    await page.route("**/api/eval/role-scores**", (route) => route.fulfill({ status: 503, json: {} }));
    const board = {
        sample: { games: 1, seats: 2, unobserved_seats: 0 },
        agents: [{
            agent_label: "test", model_name: "local/test", strategy_version: "test-v1", source: "model",
            by_role: { Werewolf: { distinct_games: 1, seats: 2, wins: 2, win_rate: 1, interventions: 3, decisions: 18 } },
        }],
        diagnostics: [{
            model_name: "lab/diagnostic-model-with-a-very-long-unbroken-name", provider: "local",
            strategy_version: "actor-v1", prompt_version: "v2", rule_pack_id: "standard", player_count: 7,
            distinct_games: 3, seats: 6, decisions: 21, requests: 20,
            wolf: { games: 3, wins: 2, win_rate: 0.6667 },
            village: { games: 0, wins: 0, win_rate: null },
            invalid: { count: 0, observed: 21, rate: 0 },
            fallback: { count: 2, observed: 19, rate: 0.1053 },
            repair: { count: null, observed: 0, rate: null },
            tokens: { total: 19800, observed: 16, coverage: 0.8, p50: 1200, p95: 1700 },
            latency_ms: { observed: 20, coverage: 1, p50: 810, p95: 3400 },
        }],
    };
    await page.route("**/api/leaderboard/role_matrix**", (route) => route.fulfill({ json: board }));
    await page.getByRole("link", { name: "跨局评测" }).click();
    await page.getByText("模型与策略表现", { exact: true }).waitFor();
    assert.match(await page.locator("body").innerText(), /暂时不可用/);
    assert.doesNotMatch(await page.locator("body").innerText(), /0[.]00|0\/0/);
    const last = page.locator("table tbody tr").first().locator("td").last();
    assert.match(await last.innerText(), /3 \/ 18/);
    const rect = await last.boundingBox();
    assert(rect && rect.width > 0 && rect.x + rect.width <= 320);
    const diagnostics = page.getByRole("region", { name: "模型运行诊断" });
    const summary = diagnostics.locator("summary");
    await summary.click();
    const detail = await diagnostics.innerText();
    for (const expected of [
        "21 条动作", "20 次请求", "66.7%", "暂无对局", "0.0%", "0 / 21", "2 / 19", "10.5%",
        "未记录", "19,800", "16 / 20", "80.0%", "1,200", "1,700", "810", "3,400",
    ]) assert(detail.includes(expected), expected);
    assert.doesNotMatch(detail, /NaN|undefined|null|0\s*\/\s*0/);
    for (const width of [320, 1440]) {
        await page.setViewportSize({ width, height: 860 });
        assert(await diagnostics.evaluate((el) => el.scrollWidth <= el.clientWidth));
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    }
    await summary.click();
    assert(!await diagnostics.locator("details").evaluate((el) => el.open));
    board.diagnostics = [];
    await page.getByRole("button", { name: "刷新", exact: true }).click();
    await diagnostics.getByText("暂无可用于诊断的模型动作。").waitFor();
    delete board.diagnostics;
    await page.getByRole("button", { name: "刷新", exact: true }).click();
    await diagnostics.getByText("当前接口未提供诊断数据。").waitFor();
    assert.match(await last.innerText(), /3 \/ 18/);
    assert.deepEqual(errors, []);
    console.log(
        "PASS",
        match,
        "SSE, offline refresh, visitor isolation, export, night/day/end, review",
        audit.decision_count, "玩家 1", firstPlayer.name, firstScore,
    );
} finally {
    await browser.close();
}
