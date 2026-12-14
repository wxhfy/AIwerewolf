// 对已有的本地服务跑真实 UI 和 API。无需 worker、外部模型或测试数据。
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseURL = process.env.WEB || "http://127.0.0.1:3001";
const browser = await chromium.launch();

async function play(width, height, role) {
    const page = await browser.newPage({
        baseURL,
        viewport: { width, height },
        reducedMotion: width < 500 ? "reduce" : "no-preference",
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
        if (r.status() >= 400 && r.url().includes("/api/")) errors.push(r.status());
    });
    page.setDefaultTimeout(10000);
    const button = (name) => page.getByRole("button", { name, exact: true });
    const press = (name) => button(name).click();
    const assertFit = async () =>
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "页面溢出");
    try {
        await page.goto("/", { waitUntil: "networkidle" });
        await assertFit();
        if (role) {
            await press("入座");
            await press(role);
            await press("确认入座");
            await press("开始");
            await page.locator(".seat.legal").first().waitFor();
            assert.equal(await page.locator(".seat small:empty").count(), 8);
            await page.reload({ waitUntil: "networkidle" });
            assert.equal(await page.locator(".identity").count(), 0);
            await press("笔记");
            await page.getByLabel("查阅座位").selectOption("3");
            await press("疑狼");
            assert.equal(await page.locator(".seat").nth(2).locator("small").innerText(), "疑狼");
            await page.reload({ waitUntil: "networkidle" });
            assert.equal(await page.locator(".seat").nth(2).locator("small").innerText(), "疑狼");
            await page.locator(".seat.legal").first().click();
            await page.locator(".actionBtns .goldBtn").click();
            await page.locator(".line.check.personal").waitFor();
        } else {
            await page.getByRole("button", { name: /12 人/ }).click();
            await press("旁观");
            await press("暂停");
            await press("切换播放速度");
            await press("下一条");
            assert.equal(await page.locator(".seat small:empty").count(), 0);
        }
        const faces = page.locator(".seat img.face");
        assert.equal(await faces.count(), role ? 9 : 12);
        const portraits = await faces.evaluateAll(async (images) => {
            await Promise.all(images.map((img) => img.decode()));
            return images.map((img) => img.currentSrc);
        });
        assert.equal(new Set(portraits).size, portraits.length, "每席应使用不同的本地小像");
        for (let i = 0; i < 130; i++) {
            const panel = page.locator(".commandPanel");
            await page.waitForFunction(() =>
                document.querySelector(
                    ".issue, .seat.legal:enabled, .controls .skip:enabled, .talkForm input, .actionBtns :enabled, .chapters",
                ),
            );
            assert.equal(await page.locator(".issue").count(), 0);
            await assertFit();
            if (await button("回看本局").count()) break;
            assert.equal(await page.locator(".chapters").count(), 0, "结算前不展示未来的章节");
            const skip = panel.locator(".skip");
            if (await skip.count()) {
                await skip.click();
            } else if (await panel.locator("#talk").count()) {
                await panel.locator("#talk").fill("我怀疑 3 号，想听听他的判断。");
                await panel.locator(".talkForm button").click();
            } else if (await page.locator(".seat.legal").count()) {
                await page.locator(".seat.legal").first().click();
                await panel.locator(".goldBtn:enabled").first().click();
            } else {
                await panel.locator(".actionBtns button:enabled").last().click();
            }
            await page.waitForTimeout(60);
        }
        await button("回看本局").waitFor();
        await press("笔记");
        await page.getByLabel("查阅座位").selectOption("1");
        assert.equal(await button("疑狼").count(), 0);
        await press("票型");
        await page.locator(".ballots").first().waitFor();
        await press("回看本局");
        await press("暂停");
        if (role) assert.equal(await page.locator(".seat small:empty").count(), 8);
        await press("终局");
        await page.getByRole("link", { name: "回村" }).click();
        await press("对局簿");
        await page.locator(".records a").first().click();
        await button("回看本局").waitFor();
        assert.deepEqual(errors, []);
        console.log("PASS", width, role || "旁观");
    } finally {
        await page.close();
    }
}
try {
    await play(1440, 900, "预言家");
    await play(390, 844);
} finally {
    await browser.close();
}
