// Run against a local Pages build (WEB). Timings cover event dispatch through React commit, not GPU paint.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({
        viewport: { width: 1440, height: 900 },
        reducedMotion: "reduce",
        serviceWorkers: "block",
    });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    // Pin the real simulator's game seed without changing UUIDs or touching existing game data.
    await page.addInitScript(() => {
        const random = crypto.getRandomValues.bind(crypto);
        crypto.getRandomValues = (values) => {
            if (values instanceof Uint32Array && values.length === 1) values[0] = 32;
            else random(values);
            return values;
        };
    });
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    const press = (name) => page.getByRole("button", { name, exact: true }).click();
    await page.getByRole("button", { name: /12 人/ }).click();
    await press("旁观");
    await press("暂停");
    for (let turn = 0; turn < 20; turn++) {
        await page.waitForSelector(".skip:enabled, .ending");
        if (await page.locator(".ending").count()) break;
        await page.locator(".skip").click();
    }
    await page.locator(".ending").waitFor();
    const rows = await page.locator(".logBody .line").count();
    assert(rows >= 120, "预期一局较长的回放");
    await press("回看本局");
    await press("暂停");
    const session = await page.context().newCDPSession(page);
    await session.send("Emulation.setCPUThrottlingRate", { rate: 4 });
    const timings = await page.evaluate(async (count) => {
        const next = document.querySelector('[aria-label="下一条"]');
        const samples = [];
        for (let i = 1; i < count - 1; i++) {
            const start = performance.now();
            next.click();
            await Promise.resolve();
            samples.push(performance.now() - start);
        }
        return samples.slice(-80);
    }, rows);
    assert.equal(await page.locator(".line").count(), rows - 1);
    await press("笔记");
    const mentions = await page.locator(".line mark").count();
    assert(mentions > 0);
    const speed = await page.evaluate(async () => {
        const button = document.querySelector(".speed");
        const before = button.textContent;
        const normalize = String.prototype.normalize;
        let scans = 0;
        const samples = [];
        try {
            String.prototype.normalize = function (form) {
                if (form === "NFKC") scans++;
                return normalize.call(this, form);
            };
            for (let i = 0; i < 50; i++) {
                const start = performance.now();
                button.click();
                await Promise.resolve();
                samples.push(performance.now() - start);
            }
        } finally {
            String.prototype.normalize = normalize;
        }
        return { samples, scans, changed: button.textContent !== before };
    });
    const stats = (values) => {
        values.sort((a, b) => a - b);
        const ms = (p) => values[Math.ceil(values.length * p) - 1].toFixed(2);
        return { medianMs: ms(0.5), p95Ms: ms(0.95) };
    };
    console.log({ rows, next: stats(timings), speed: stats(speed.samples), rescans: speed.scans });
    assert(speed.changed);
    assert.equal(await page.locator(".line mark").count(), mentions);
    await page.locator(".line.speech").filter({ has: page.locator("mark") }).first().locator(".revisit").click();
    await press("终局");
    await press("票型");
    await page.locator(".ballots .revisit").first().click();
    assert.equal(await page.locator(".ballots").count(), 1, "跳转后不可展示后续票型");
    assert.deepEqual(errors, []);
    assert.equal(speed.scans, 0, "切换倍速不应重新解析笔记里的座号");
} finally {
    await browser.close();
}
