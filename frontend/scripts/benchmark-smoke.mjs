// Run with the local studio. Only creates fixed-strategy tasks, never calls a model.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { chromium } from "playwright";

const browser = await chromium.launch({
    channel: process.env.CHROME_CHANNEL || undefined,
});
try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(8000);
    await page.goto("http://127.0.0.1:18791/", { waitUntil: "networkidle" });
    await page.click("#toggle");
    await page.fill("#username", "smoke-" + randomBytes(6).toString("hex"));
    await page.fill("#password", randomBytes(24).toString("hex"));
    await page.click("#submit");
    await page.waitForSelector("#new");
    await page.click("#new");
    await page.selectOption("#route", "local");
    await page.fill("#setname", "七人换边回归");
    await page.fill("#seeds", "441");
    await page.click("#save");
    await page.getByText("已保存测评集。").waitFor();
    page.once("dialog", (dialog) => dialog.accept());
    await page.click("#remove");
    await page.waitForFunction(
        () => document.querySelector("#remove").disabled,
    );
    await page.click("#launch");
    await page.waitForFunction(
        () =>
            document
                .querySelector("#basis")
                .textContent.includes("纳入 2 局") &&
            !document.querySelector("#results").hidden,
        null,
        { timeout: 60000 },
    );
    await page.locator(".preview select").first().waitFor();
    assert.equal(await page.locator("#ranking tr").count(), 2);
    await page.locator(".preview select").first().selectOption({ index: 1 });
    await page.selectOption("#game", "1");
    await page.click("#single");
    assert.equal(await page.inputValue("#mode"), "fixed");
    for (const seat of [1, 3]) {
        for (const n of [1, 2, 3])
            await page
                .locator('[value="fixed-' + n + '"]')
                .setChecked(n === seat);
        await page.click("#start");
        await page.waitForFunction(
            (n) =>
                document.querySelector("#summary strong")?.textContent ===
                    "固定投 " + n + " 号" &&
                document.querySelectorAll("#summary strong").length === 1,
            seat,
        );
    }
    const checks = page.locator("#history input");
    await checks.nth(0).check();
    await checks.nth(1).check();
    await page.click("#merge");
    await page.getByText(/历史对比/).waitFor();
    assert.match(await page.innerText("#reference"), /3 号命中 3 \/ 4/);
    await page.click("[data-filter=diff]");
    assert.equal(await page.locator("#unit details").count(), 4);
    await page.locator("#unit summary").first().click();
    await page
        .getByText(/预期胜率/)
        .first()
        .waitFor();
    const [download] = await Promise.all([
        page.waitForEvent("download"),
        page.click("#download"),
    ]);
    await page.setInputFiles("#files", await download.path());
    await page.getByText(/导入预览/).waitFor();
    assert.equal(await page.locator("#summary .card").count(), 2);
    await page.setInputFiles("#files", {
        name: "broken.json",
        mimeType: "application/json",
        buffer: Buffer.from("{}"),
    });
    await page.getByText(/请检查文件格式/).waitFor();
    assert.equal(await page.locator("#summary .card").count(), 2);
    for (const width of [390, 768, 1120, 1440]) {
        await page.setViewportSize({ width, height: 840 });
        assert(
            await page.evaluate(
                () => document.documentElement.scrollWidth <= innerWidth,
            ),
        );
    }
    assert.deepEqual(errors, []);
    console.log("Benchmark studio smoke passed");
} finally {
    await browser.close();
}
