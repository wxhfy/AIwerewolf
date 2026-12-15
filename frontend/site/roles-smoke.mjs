// Run against the local Pages build. Reading the book must not depend on the simulation engine.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    let release;
    const gate = new Promise((resolve) => { release = resolve; });
    await page.route("**/engine-0.bin", async (route) => {
        await gate;
        await route.continue();
    });
    const button = (name) => page.getByRole("button", { name, exact: true });
    const book = page.getByRole("dialog", { name: "角色图鉴" });
    const role = (name) => book.getByRole("radio", { name, exact: true });
    const available = book.getByRole("group", { name: "适用人数" });
    const rosters = {
        村民: [8, 9, 10, 12], 预言家: [8, 9, 10, 12], 女巫: [8, 9, 10, 12], 猎人: [8, 9, 10, 12],
        守卫: [8, 10, 12], 白痴: [12], 狼人: [8, 9, 10, 12], 白狼王: [10, 12],
    };
    await page.goto(url);
    await page.getByRole("button", { name: "先逛大厅" }).click();
    await button("角色图鉴").click();
    await book.waitFor();
    assert.equal(await book.getByRole("radio").count(), 8);
    for (const [name, counts] of Object.entries(rosters)) {
        await role(name).check();
        assert.equal(await book.getByRole("heading", { name, exact: true }).count(), 1);
        assert.deepEqual((await available.getByRole("button").allTextContents()).map((s) => parseInt(s)), counts);
        assert.equal(await available.locator('[aria-pressed="true"]').count(), 1);
    }
    for (const width of [1024, 390, 320]) {
        await page.setViewportSize({ width, height: 640 });
        for (const name of Object.keys(rosters)) {
            await role(name).check();
            assert(await book.evaluate((el) => el.scrollWidth <= el.clientWidth + 1 && el.clientWidth <= innerWidth));
            assert(await button("选此身份").evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight));
        }
    }
    await button("好人").click();
    assert.equal(await book.getByRole("radio").count(), 6);
    await button("狼队").click();
    assert.equal(await book.getByRole("radio").count(), 2);
    await role("狼人").focus();
    await page.keyboard.press("ArrowRight");
    assert(await role("白狼王").isChecked());
    assert.equal(await page.evaluate(() => document.documentElement.dataset.engine), "loading");
    await available.getByRole("button", { name: /12/ }).click();
    await button("选此身份").press("Enter");
    const pick = page.getByRole("dialog", { name: /选择身份.*12 人/ });
    await pick.waitFor();
    assert.equal(await pick.getByRole("button", { name: "白狼王" }).getAttribute("aria-pressed"), "true");
    await page.keyboard.press("Escape");
    release();
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes", null, { timeout: 60000 });
    await page.context().setOffline(true);
    await page.reload();
    await button("角色图鉴").click();
    await page.keyboard.press("Escape");
    await book.waitFor({ state: "hidden" });
    await button("角色图鉴").click();
    await role("白痴").check();
    await button("选此身份").click();
    await pick.getByRole("button", { name: "确认入座" }).click();
    await page.getByRole("heading", { name: "白痴", exact: true }).waitFor({ timeout: 30000 });
    await button("开始").click();
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 12);
    assert.deepEqual(errors, []);
    console.log("PASS 引擎下载中查看八个身份、人数限制、筛选与键盘、窄屏选角、断网从图鉴开十二人局");
} finally {
    await browser.close();
}
