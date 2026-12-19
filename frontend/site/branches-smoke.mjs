// End-to-end example uses the same two seeded continuations as the quick table.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    for (const width of [390, 1366]) {
        const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: "reduce" });
        const errors = [], requests = [];
        page.on("pageerror", err => errors.push(err.message));
        page.on("request", req => requests.push(req.url()));
        const res = await page.goto(new URL("demo/branches/", base).href);
        assert.equal(res.status(), 200);
        const result = page.locator("#comparison");
        assert(!await result.isVisible());
        await page.context().setOffline(true);
        await page.getByText("听一句传徽线索").click();
        assert.match(await page.locator("#clue").innerText(), /我保5号/);
        assert.match(await page.locator("#quote").innerText(), /我投8号/);
        const guess = page.getByRole("button", {name: width === 390 ? "好人仍胜" : "狼队翻盘"});
        await guess.click();
        await result.waitFor();
        assert.match(await page.locator("#verdict").innerText(), width === 390 ? /猜错/ : /猜对/);
        for (const [arm, first, last, winner] of [["control",8,7,"好人胜"],["changed",10,5,"狼队胜"]]) {
            const column = result.locator("#" + arm);
            const text = await column.innerText();
            assert(text.includes("4 号传给 " + first + " 号"));
            assert(text.includes(first + " 号传给 " + last + " 号"));
            assert(text.includes(winner));
            assert(text.includes("8 号开枪带走 10 号"));
            assert.match(await column.locator(".shift").innerText(), /^7 号投/);
            await column.locator("summary").click();
            assert.doesNotMatch(await column.innerText(), /夜袭|查验结果 ·|狼队密议/);
            assert(await column.locator("li").count() > 10);
        }
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await page.getByRole("button", {name:"再猜一次"}).click();
        assert(!await result.isVisible());
        assert.equal(requests.length, 1);
        assert.deepEqual(errors, []);
        await page.close();
    }
    console.log("PASS 十人传徽改票，离线双路线、两次传徽、猎人开枪和胜负逆转");
} finally {
    await browser.close();
}
