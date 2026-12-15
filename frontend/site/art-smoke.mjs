// A cold visitor can see the village and every seat before any artwork arrives.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
let deliver;
const wait = new Promise(resolve => { deliver = resolve; });
try {
    const page = await browser.newPage({ serviceWorkers: "block", reducedMotion: "reduce", viewport: { width: 390, height: 844 } });
    page.setDefaultTimeout(15000);
    await page.route("**/*.webp", async route => { await wait; await route.continue(); });
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/", { waitUntil: "commit" });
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
