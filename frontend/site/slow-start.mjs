// A player can sit down while the WASM file is still downloading on a slow connection.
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
    await page.route("**/pyodide.asm.wasm", async (route) => {
        started();
        await gate;
        await route.continue();
    });
    await page.clock.install();
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await page.getByRole("button", { name: "旁观", exact: true }).click();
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
    console.log("PASS 首次下载 180 秒后正常进入旁观局");
} finally {
    await browser.close();
}
