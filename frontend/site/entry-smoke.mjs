// Slow CSS/JS must not leave a flash of bare text, or a dead screen after a network failure.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ reducedMotion: "reduce" });
    page.setDefaultTimeout(6000);
    let resume;
    const gate = new Promise((resolve) => { resume = resolve; });
    await page.route(/\/game\.(css|js)$/, async route => {
        await gate;
        await route.continue();
    });
    await page.goto(base, { waitUntil: "commit" });
    const status = page.getByRole("status");
    await status.waitFor({ timeout: 2500 });
    for (const [width, height] of [[1440, 900], [320, 568]]) {
        await page.setViewportSize({ width, height });
        const rect = await status.boundingBox();
        assert(Math.abs(rect.x + rect.width / 2 - width / 2) < 2);
        assert(Math.abs(rect.y + rect.height / 2 - height / 2) < height * 0.18);
        assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
    }
    const lit = page.locator("#lights [data-lit]");
    await lit.click();
    assert.match(await status.innerText(), /连中 1 盏/);
    await page.keyboard.press(await lit.getAttribute("data-key"));
    assert.match(await status.innerText(), /连中 2 盏/);
    await page.locator("#lights button:not([data-lit])").first().click();
    assert.match(await status.innerText(), /最佳 2/);
    resume();
    await page.getByRole("button", { name: "入座", exact: true }).waitFor();
    await page.close();
    for (const file of ["game.js", "game.css"]) {
        const retry = await browser.newPage();
        await retry.route("**/" + file, route => route.abort(), { times: 1 });
        // A stalled title must not block recovery after the stylesheet or script fails.
        let releaseTitle;
        const artwork = new Promise(resolve => { releaseTitle = resolve; });
        await retry.route("**/moon/title.webp", async route => {
            await artwork;
            await route.continue();
        });
        const reload = retry.getByRole("button", { name: "重新加载" });
        try {
            await retry.goto(base, { waitUntil: "commit" });
            await reload.waitFor({ timeout: 3000 });
        } finally {
            releaseTitle();
        }
        await reload.click({ timeout: 3000 });
        await retry.locator(".heroActions").waitFor();
        await retry.close();
    }
    console.log("PASS 脚本与样式未到也能居中显示，断网失败后可重试");
} finally {
    await browser.close();
}
