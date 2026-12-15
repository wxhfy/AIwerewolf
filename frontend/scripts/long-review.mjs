// Simulate a seven-minute analysis using the browser clock, without calling a model.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({ baseURL: process.env.WEB || "http://127.0.0.1:3001" });
    const start = Date.now();
    await page.clock.install({ time: new Date(start) });
    await page.clock.pauseAt(new Date(start + 1000));
    let ready = false;
    let requests = 0;
    await page.route("**/api/games/*/reviews/status", (route) => {
        requests++;
        return route.fulfill({ json: { hasHtml: false, hasMarkdown: ready } });
    });
    await page.route("**/api/v1/matches/*/analysis", (route) =>
        route.fulfill({ json: {
            job: { status: ready ? "completed" : "running" }, match_status: "finished",
            scoring_tiers: {}, strategy_counts: {}, decision_count: 29, evaluated_decision_count: ready ? 29 : 0,
        } }),
    );
    await page.goto("/games/00000000-0000-4000-8000-000000000001/report?lang=zh");
    await page.getByText("复盘报告生成中", { exact: true }).waitFor();
    for (let seconds = 0; seconds < 420; seconds += 3) {
        await page.clock.fastForward(3000);
        await page.waitForTimeout(40);
    }
    assert(requests > 10 && requests < 65, "长任务应降低查询频率，实际已轮询 " + requests + " 次");
    ready = true;
    await page.clock.fastForward(30000);
    await page.getByText("下载复盘", { exact: true }).waitFor({ timeout: 5000 });
    const count = requests;
    await page.clock.fastForward(60000);
    assert.equal(requests, count);
    console.log("PASS 七分钟分析仍可自动完成，完成后停止查询，次数", count);
} finally {
    await browser.close();
}
