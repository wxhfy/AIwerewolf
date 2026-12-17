import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
const failures = [];
function inspect(page) {
    page.setDefaultTimeout(60000);
    page.on("pageerror", (error) => failures.push(error.message));
    page.on("request", (request) => {
        if (
            request.url().startsWith("http") &&
            (!request.url().startsWith(url) || request.url().includes("/api/"))
        )
            failures.push(request.url());
    });
    page.on("response", (response) => {
        if (response.status() >= 400) failures.push(response.status() + " " + response.url());
    });
}
try {
    const a = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 390, height: 844 } });
    const page = await a.newPage();
    inspect(page);
    const press = (name) => page.getByRole("button", { name, exact: true }).click();
    await page.goto(url);
    await page.locator(".readerId").waitFor({ state: "attached" });
    const guest = await page.locator(".readerId").textContent();
    await page.getByRole("link", { name: "七人选段" }).click();
    await page.locator(".excerpt").waitFor();
    await press("终局");
    const scores = page.locator(".excerptScore");
    await scores.first().waitFor();
    const labels = await scores.allTextContents();
    assert.equal(labels.length, 7);
    labels.forEach((label, index) => {
        assert.equal(label.split(" · ")[0], "玩家 " + (index + 1));
        assert.match(label, / · \d+\.\d 分$/);
    });
    assert.equal(labels[0], "玩家 1 · 53.8 分");
    assert.equal(labels[4], "玩家 5 · 86.0 分");
    await page.getByRole("link", { name: "回村" }).click();
    await press("入座");
    await press("预言家");
    await press("确认入座");
    await press("开始");
    await page.locator(".seat.legal").first().waitFor();
    const link = page.url();
    const other = await browser.newPage();
    inspect(other);
    await other.goto(link);
    await other.getByText(/当前浏览器找不到/).waitFor();
    assert.equal(await other.locator(".seat").count(), 0);
    await other.locator(".navBack").click();
    await other.locator(".readerId").waitFor();
    assert.notEqual(guest, await other.locator(".readerId").textContent());
    await other.close();
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    await a.setOffline(true);
    await page.reload();
    // A second tab has the same local identity but must not overwrite the winner of the race.
    const same = await a.newPage();
    inspect(same);
    await same.goto(link);
    await same.getByRole("button", { name: "开始", exact: true }).click();
    await same.locator(".seat.legal").last().click();
    await page.locator(".seat.legal").first().click();
    await page.locator(".actionBtns .goldBtn").click();
    await page.locator(".line.check.personal").waitFor();
    const first = await page.locator(".line.check.personal").textContent();
    await same.locator(".actionBtns .goldBtn").click();
    await same.getByText(/另一标签页已行动/).waitFor();
    await same.close();
    await page.reload();
    await page.locator(".line.check.personal").waitFor();
    assert.equal(await page.locator(".line.check.personal").textContent(), first);
    await page.locator(".navBack").click();
    await press("旁观");
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 9);
    assert.deepEqual(failures, []);
    console.log("PASS 七人选段、跨访客隔离、跨标签冲突、断网刷新后查验、再次刷新与离线新开局，无服务端请求");
} finally {
    await browser.close();
}
