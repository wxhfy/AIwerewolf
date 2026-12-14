// A normal reload may have the HTTP cache. A first visit must also work without it.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const context = await browser.newContext();
    const counts = new Map();
    await context.route("**/*", async (route) => {
        const path = new URL(route.request().url()).pathname.split("/").at(-1);
        if (["engine.bin", "python_stdlib.zip", "decoder.wasm"].includes(path)) {
            counts.set(path, (counts.get(path) || 0) + 1);
        }
        await route.continue();
    });
    const page = await context.newPage();
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    for (const path of ["engine.bin", "python_stdlib.zip", "decoder.wasm"]) {
        assert.equal(counts.get(path), 1, path + " should not be downloaded twice");
    }
    await context.setOffline(true);
    await page.reload();
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 9);
    console.log("PASS 关闭 HTTP 缓存时引擎仅下载一次，断网重开可用");
    await context.close();

    const retry = await browser.newPage();
    await retry.route("**/engine.bin", (route) => route.abort(), { times: 1 });
    await retry.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await retry.waitForFunction(() => document.documentElement.dataset.engine === "failed", null, { timeout: 15000 });
    await retry.getByRole("button", { name: "旁观", exact: true }).click();
    await retry.locator(".seat").first().waitFor();
    console.log("PASS 首次下载中断后可原页重试");
} finally {
    await browser.close();
}
