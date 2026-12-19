// A cold visitor can see the village and every seat before any artwork arrives.
import assert from "node:assert/strict";
import { statSync } from "node:fs";
import { chromium } from "playwright";

// Keep the transparent brush title sharp at 2x, with a separate transfer budget.
const title = new URL("dist/moon/title.webp", import.meta.url);
assert.ok(statSync(title).size <= 40 * 1024, "HD title exceeds 40 KiB");

const browser = await chromium.launch();
let deliver;
const wait = new Promise(resolve => { deliver = resolve; });
try {
    const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
    const slow = await browser.newPage({ reducedMotion: "reduce" });
    let start;
    const gate = new Promise(resolve => { start = resolve; });
    await slow.route("**/worker.js", async route => { await gate; await route.continue(); });
    const art = [];
    slow.context().on("request", r => {
        if (/\.(webp|woff2)$|\/sw\.js$/.test(r.url())) art.push(r.url().split("/").pop());
    });
    await slow.goto(base, { waitUntil: "domcontentloaded" });
    await slow.locator(".heroActions").waitFor({ state: "attached" });
    await slow.locator("#arrival").waitFor({ state: "hidden", timeout: 3000 });
    assert.equal(await slow.evaluate(() => document.documentElement.dataset.engine), "loading");
    assert.equal(await slow.evaluate(() => performance.getEntriesByType("resource")
        .some(r => r.name.endsWith("/game.css"))), false, "进村不应再等独立样式请求");
    assert.deepEqual(art, [], "高清图、字体和离线缓存不能抢规则脚本的带宽");
    start();
    await slow.waitForFunction(() => document.documentElement.style.getPropertyValue("--village-title"));
    assert.ok(await slow.evaluate(async () => {
        const title = new Image();
        title.src = "./moon/title.webp";
        await title.decode();
        return title.naturalWidth >= 1100;
    }));
    await slow.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    assert(art.includes("ink.webp"));
    const foreground = await slow.evaluate(() => performance.getEntriesByType("resource")
        .filter(r => r.name.endsWith(".woff2")).map(r => r.name.split("/").pop()));
    assert.deepEqual(foreground, ["menu.woff2"], "大厅只使用入口字形，牌桌字体走离线缓存");
    assert(await slow.evaluate(async () => {
        const cache = (await caches.keys()).find(name => name.startsWith("moon-pages:"));
        const font = await (await caches.open(cache)).match("./moon/hand.woff2");
        return font?.headers.get("Content-Type") === "font/woff2" && (await font.blob()).size > 0;
    }), "完整牌桌字体仍需离线可用");
    await slow.close();
    const page = await browser.newPage({ serviceWorkers: "block", reducedMotion: "reduce", viewport: { width: 390, height: 844 } });
    page.setDefaultTimeout(15000);
    await page.route("**/*.webp", async route => { await wait; await route.continue(); });
    await page.goto(base, { waitUntil: "commit" });
    const preview = async (selector, pseudo) => {
        const image = await page.locator(selector).evaluate((el, pseudo) =>
            getComputedStyle(el, pseudo).backgroundImage, pseudo);
        assert.match(image, /data:image\/webp/, selector);
    };
    await preview(".valley");
    await preview(".menu h1");
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.getByRole("button", { name: "暂停", exact: true }).click();
    await preview(".landscape");
    await preview(".landscape", "::before");
    const faces = page.locator(".seat img.face");
    const placeholders = await faces.evaluateAll(images => images.map(img => ({
        waiting: !img.complete, image: getComputedStyle(img).backgroundImage,
    })));
    assert.equal(placeholders.length, 9);
    assert(placeholders.every(p => p.waiting && p.image.includes("data:image/webp")));
    assert.equal(new Set(placeholders.map(p => p.image)).size, 9);
    deliver();
    const sizes = await faces.evaluateAll(images => Promise.all(images.map(async img => {
        await img.decode();
        return img.naturalWidth;
    })));
    assert(sizes.every(width => width >= 256));
    console.log("PASS 慢网首屏标题、日夜山景与九张独立头像，原图到达后完整解码");
} finally {
    deliver();
    await browser.close();
}
