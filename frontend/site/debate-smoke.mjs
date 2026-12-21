import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 20000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.addInitScript(() => {
        const random = crypto.getRandomValues.bind(crypto);
        crypto.getRandomValues = values =>
            values instanceof Uint32Array && values.length === 1 ? values.fill(2) : random(values);
    });
    const button = name => page.getByRole("button", { name, exact: true });
    const press = name => button(name).click();
    const draft = page.locator("#talk:enabled");
    const seat = n => page.locator(".seat").nth(n - 1).click();
    const confirm = () => page.locator(".actionBtns .goldBtn:enabled").click();

    async function advanceUntil(selector) {
        for (let i = 0; i < 60; i++) {
            await page.locator(".skip:enabled, .seat.legal:enabled, #talk:enabled, .actionBtns :enabled, .hearingPass:enabled, .ending").first().waitFor();
            if (await page.locator(selector).count()) return;
            const skip = page.locator(".skip:enabled");
            if (await skip.count()) await skip.click();
            else if (await draft.count()) {
                await draft.fill("过。");
                await press("结束发言");
            } else if (await button("不上警").count()) await press("不上警");
            else if (await page.locator(".hearingPass:enabled").count()) await press("不接话，直接投票");
            else if (await page.locator(".seat.legal").count()) {
                await page.locator(".seat.legal").first().click();
                await confirm();
            } else assert.fail("未能推进到 " + selector);
        }
        assert.fail("超出行动次数");
    }

    await page.goto(url);
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    for (const name of ["入座", "村民", "确认入座", "开始"]) await press(name);
    await advanceUntil(".debate");
    await draft.fill("我有个疑问。");
    await seat(3);
    await press("问 3 号投谁");
    await page.getByText("3 号报票 6 号", { exact: true }).waitFor();
    const response = await page.locator(".announcement p").textContent();
    assert.match(response, /我投6号/);
    await page.context().setOffline(true);
    await page.reload();
    await draft.waitFor();
    assert.equal(await draft.inputValue(), "我有个疑问。");
    assert.equal(await page.locator(".seat.legal, .askSeat").count(), 0);
    await press("力保");
    assert.match(await draft.inputValue(), /我保3号/);
    assert.equal(await page.locator(".line.speech").filter({ hasText: "我保3号" }).count(), 0);
    await draft.fill("我投3号。");
    await press("结束发言");
    await advanceUntil(".turnRow");
    await seat(4);
    await confirm();
    await advanceUntil(".ending");
    await press("记事");
    assert.match(await page.locator(".logBody").textContent(), /你说投3号，最后却投了4号/);
    await press("票型");
    assert.match(await page.locator(".pledgeProof").innerText(), /3 号报票 6 号.*如约投出/);
    await press("听原话");
    assert.equal(await page.locator(".announcement p").textContent(), response);
    assert.equal(await page.locator(".pledgeProof").count(), 0);
    assert.equal(await page.locator(".seat small:empty").count(), 8);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
    console.log("PASS 点名问票、断网刷新、接话草稿、改票追问、结算回听不提前显示票型");
} finally {
    await browser.close();
}
