import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.addInitScript(() => {
        window.tones = [];
        const start = OscillatorNode.prototype.start;
        OscillatorNode.prototype.start = function (...args) {
            window.tones.push(this.type);
            return start.apply(this, args);
        };
    });
    const press = name => page.getByRole("button", { name, exact: true }).click();
    await page.clock.install();
    await page.goto((process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/") + "#/demo/replay");
    await press("跳过动画");
    await press("暂停");
    assert.equal(await page.evaluate(() => window.tones.length), 0);
    await press("开启音效");
    await page.evaluate(() => { window.tones = []; });
    await page.locator(".chapters").getByText("警徽竞选", { exact: true }).click();
    await press("跳过动画");
    assert(await page.evaluate(() => window.tones.length > 0));
    const light = page.locator(".seat.acting .avatar");
    assert.equal(await light.evaluate(el => getComputedStyle(el, "::before").animationName), "breathing");
    await press("下一步");
    await press("播放");
    await page.clock.fastForward(12000);
    const line = page.locator(".announcement p");
    const typing = page.locator(".announcement [data-typing]");
    await typing.waitFor({ timeout: 15000 });
    assert(await page.evaluate(() => CSS.highlights.get("village-unread")?.size === 1));
    const full = await line.textContent();
    const height = (await line.boundingBox()).height;
    await typing.click();
    assert.equal(await line.textContent(), full);
    assert(Math.abs((await line.boundingBox()).height - height) < 1);
    await typing.waitFor({ state: "hidden" });
    await press("暂停");
    await press("关闭音效");
    await page.evaluate(() => { window.tones = []; });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await press("下一步");
    assert.equal(await typing.count(), 0);
    assert.equal(await light.evaluate(el => getComputedStyle(el, "::before").animationName), "none");
    await press("下一步");
    assert.equal(await page.evaluate(() => window.tones.length), 0);
    await page.getByRole("link", { name: "回村" }).click();
    await page.getByRole("button", { name: "入座", exact: true }).waitFor();
    assert.deepEqual(errors, []);
    console.log("PASS 呼吸灯、分场音效、逐字发言与点按展开、静音与减少动态效果");
} finally {
    await browser.close();
}
