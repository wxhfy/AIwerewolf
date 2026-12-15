import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 320, height: 640 }, reducedMotion: "reduce" });
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes", null, { timeout: 60000 });
    await page.context().setOffline(true);
    const seal = page.getByRole("button", { name: "月隐村印" });
    await seal.waitFor({ timeout: 3000 });
    const book = page.getByRole("dialog", { name: "无名村志" });
    const press = (name) => book.getByRole("button", { name, exact: true }).click();
    await seal.focus();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Space");
    assert.equal(await book.count(), 0);
    await seal.click();
    await book.waitFor();
    await press("村");
    assert.equal(await book.locator(".imprint").count(), 0);
    await press("付");
    await page.keyboard.press("Escape");
    await seal.click();
    assert.equal(await book.locator(".imprint").count(), 1);
    for (const glyph of ["穆", "王", "一", "玉", "松", "涵", "玲", "磊"]) {
        await press(glyph);
    }
    await book.getByText("月隐村开发者", { exact: true }).waitFor();
    assert.deepEqual(await book.locator(".imprint").allTextContents(), ["付", "一", "涵", "穆", "玉", "玲", "王", "松", "磊"]);
    assert(await book.evaluate((el) => el.scrollWidth <= el.clientWidth));
    await press("再猜一次");
    assert.equal(await book.locator(".imprint").count(), 0);
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 9);
    console.log("PASS 离线叩印、键盘打开、错字提示、断点续猜、三枚印文、重新猜谜及正常开局");
} finally {
    await browser.close();
}
