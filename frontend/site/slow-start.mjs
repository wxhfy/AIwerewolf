// A player can sit down while the game worker is still downloading on a slow connection.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({ reducedMotion: "reduce" });
    let release;
    const gate = new Promise((resolve) => {
        release = resolve;
    });
    let started;
    const waiting = new Promise((resolve) => {
        started = resolve;
    });
    await page.route("**/worker.js", async (route) => {
        started();
        await gate;
        await route.continue();
    });
    let startLobby;
    const lobby = new Promise(resolve => { startLobby = resolve; });
    await page.route("**/game.js", async route => { await lobby; await route.continue(); });
    await page.clock.install();
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/", { waitUntil: "commit" });
    const progress = page.getByRole("progressbar", { name: "加载进度" });
    await page.waitForFunction(() => document.querySelector("#arrival progress")?.value > 0);
    assert.equal(await page.locator("#arrivalText").innerText(), "加载中");
    assert.doesNotMatch(await page.locator("#arrival").innerText(), /资源|下载/);
    const partial = await progress.evaluate(el => el.position);
    assert(partial > 0 && partial < 1);
    await page.locator("#lights [data-lit]").click();
    startLobby();
    assert.equal(await progress.evaluate(el => el.position) < 1, true);
    await page.getByRole("button", { name: "先逛大厅" }).click();
    await page.getByRole("button", { name: "入座", exact: true }).click();
    await page.getByRole("button", { name: "确认入座" }).click();
    assert.match(await page.locator("#streak").innerText(), /连中 1 盏/);
    await page.getByRole("button", { name: "取消等待" }).click();
    await page.waitForFunction(() => document.activeElement?.textContent.trim() === "确认入座", null, { timeout: 3000 });
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => document.activeElement?.textContent.trim() === "旁观", null, { timeout: 3000 });
    await page.keyboard.press("Enter");
    await waiting;
    await page.clock.fastForward(180000);
    assert.equal(
        await page.evaluate(() => document.documentElement.dataset.engine),
        "loading",
        "下载规则时不应该消耗对局计算的超时时间",
    );
    release();
    await page.locator(".seat").first().waitFor({ timeout: 20000 });
    assert.equal(await page.locator(".seat").count(), 9);
    const count = await page.evaluate(() => new Promise(resolve => {
        const request = indexedDB.open("moon-pages-" + location.pathname);
        request.onsuccess = () => {
            const q = request.result.transaction("tables").objectStore("tables").count();
            q.onsuccess = () => resolve(q.result);
        };
    }));
    assert.equal(count, 1, "取消排队不应创建多余存档");
    console.log("PASS 首次下载 180 秒后正常进入旁观局");
} finally {
    await browser.close();
}
