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
    await page.getByRole("spinbutton").fill("17");
    await click("保存");
    assert.equal(
        await page.evaluate(() => JSON.parse(localStorage.getItem("gameSettings")).modelProvider),
        "siliconflow",
    );
    await click("7");
    const created = page.waitForResponse(
        (r) => r.url().endsWith("/api/rooms") && r.request().method() === "POST",
    );
    const prepared = page.waitForResponse((r) => r.url().includes("/prepare?"));
    await click("开始 AI 对局");
    const response = await created;
    assert.equal(response.request().postDataJSON().seed, 17);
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
    await ctx.setOffline(false);
    await page.locator(".offlineNotice").waitFor({ state: "hidden" });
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
    const audit = await (await ctx.request.get("/api/v1/matches/" + match + "/analysis")).json();
    assert.equal(audit.job.status, "completed");
    const phases = Object.values(audit.debate_phases);
    assert.equal(phases.reduce((n, row) => n + row.skill_loads, 0), audit.debate_quality.challenge_skill_loads);
    assert.equal(phases.reduce((n, row) => n + row.scored_turns, 0), audit.debate_quality.scored_turns);
    const speech = audit.debate_phases.DAY_SPEECH;
    assert(speech.speech_turns > 0 && speech.speech_turns === speech.skill_loads);
    await page.getByText("按阶段查看对质", { exact: true }).click();
    const discussion = page.getByRole("row", { name: /白天讨论/ });
    assert.deepEqual(await discussion.locator("td").allTextContents(), [
        String(speech.speech_turns),
        String(speech.skill_loads),
        String(speech.challenges),
        String(speech.replies),
        speech.mean_dialogue_score?.toFixed(2) ?? "—",
    ]);
    assert.equal(audit.trace_gaps, 0);
    assert.equal(audit.learning_status, "blocked");
    assert.equal(audit.learning_block_reason, "simulated_model");
    assert.deepEqual(audit.strategy_counts, {});
    assert.equal(audit.decision_count, audit.evaluated_decision_count);
    assert(audit.decision_count > 0);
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
