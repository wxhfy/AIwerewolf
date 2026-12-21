// Exercise the same table with and without citing a real public statement.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
async function play(cite, width) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: "reduce" });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 20000);
    await page.addInitScript(() => {
        const getRandomValues = crypto.getRandomValues.bind(crypto);
        crypto.getRandomValues = values =>
            values instanceof Uint32Array && values.length === 1 ? values.fill(42) : getRandomValues(values);
    });
    const click = name => page.getByRole("button", { name, exact: true }).click();
    const draft = page.locator("#talk:enabled");
    const vote = async n => {
        await page.locator(".seat").nth(n - 1).click();
        await page.locator(".actionBtns .goldBtn:enabled").click();
    };
    const panel = page.locator(".hearing");
    const quote = panel.getByRole("button", { name: /引用 9 号.*指向 2 号/ });
    const log = page.locator(".logBody");
    const skips = page.locator(".skip:enabled");

    async function reach(selector) {
        for (let i = 0; i < 40; i++) {
            await panel.or(skips).or(page.locator(selector)).first().waitFor();
            if (await page.locator(selector).count()) return;
            if (await panel.count()) assert.fail("unexpected second hearing");
            await skips.click();
        }
        assert.fail("never reached " + selector);
    }

    await page.goto(url);
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    for (const name of ["入座", "村民", "确认入座", "开始"]) await click(name);
    await reach(".commandPanel button:has-text('不上警')");
    await click("不上警");
    await reach(".seat.legal:enabled");
    await vote(3);
    await reach("#talk:enabled");
    await draft.fill("我怀疑3号。");
    await click("结束发言");
    await reach(".hearing");
    assert.match(await panel.innerText(), /3 号 岚音 点你的名/);
    assert.match(await quote.innerText(), /我来归票2号/);
    assert.doesNotMatch(await log.innerText(), /第 1 天 · 放逐/);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    if (cite) {
        await page.context().setOffline(true);
        await page.reload();
        await quote.waitFor();
        assert.doesNotMatch(await log.innerText(), /第 1 天 · 放逐/);
        await quote.click();
    } else {
        await click("不接话，直接投票");
    }
    await panel.waitFor({ state: "hidden" });
    await reach(".seat.legal:enabled");
    assert.doesNotMatch(await log.innerText(), /第 1 天 · 放逐/);
    assert.equal(await log.locator(".quotedLine").count(), cite ? 1 : 0);
    if (cite) assert.match(await log.locator(".quotedLine").innerText(), /9 号.*我来归票2号/);
    await vote(4);
    await reach(".skip:enabled");
    for (let i = 0; i < 5 && !(await log.innerText()).includes("3 号 岚音 投给"); i++) await skips.click();
    const text = (await log.innerText()).split("第 1 天 · 放逐").at(-1);
    assert.match(text, new RegExp(cite ? "3 号 岚音 投给 2 号" : "3 号 岚音 投给 1 号"));
    assert.deepEqual(errors, []);
    console.log("PASS 票前对质", cite ? "断网刷新后引用，改投 2 号" : "跳过，仍投 1 号", width);
    await page.close();
}
try {
    await play(true, 390);
    await play(false, 1366);
} finally {
    await browser.close();
}
