import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 320, height: 640 } });
    page.setDefaultTimeout(6000);
    let resume;
    const wait = new Promise(resolve => { resume = resolve; });
    await page.route("**/worker.js", async route => { await wait; await route.continue(); });
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    const click = name => page.getByRole("button", { name, exact: true }).click();
    await page.getByRole("button", { name: "入座", exact: true }).waitFor();
    await click("村口推理");
    const dialog = page.getByRole("dialog", { name: "村口推理" });
    for (const [i, count] of [1, 2, 2].entries()) {
        const lines = await dialog.locator(".testimony q").allTextContents();
        assert.equal(lines.length, 4 + i);
        // Solve from the displayed testimony, independently of the app's answers.
        const solutions = [];
        for (let m = 0; m < 1 << lines.length; m++) {
            const wolf = seat => !!(m & (1 << (seat - 1)));
            if (lines.filter((_, index) => wolf(index + 1)).length !== count) continue;
            if (lines.every((line, index) => {
                const [a, b] = line.match(/\d+/g).map(Number);
                const correct = b ? (wolf(a) === wolf(b)) === line.includes("同阵营")
                    : wolf(a) === line.includes("狼人");
                return correct !== wolf(index + 1);
            })) solutions.push(lines.map((_, n) => n + 1).filter(wolf));
        }
        assert.equal(solutions.length, 1);
        assert(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        const seats = dialog.locator(".testimony button");
        if (!i) {
            await click("提示");
            await seats.nth(1).click();
            await click("验明身份");
            assert.match(await dialog.getByRole("status").innerText(), /矛盾/);
            await seats.nth(1).click();
        }
        for (const n of solutions[0]) await seats.nth(n - 1).click();
        await click("验明身份");
        assert.match(await dialog.getByRole("status").innerText(), /破案/);
        if (i < 2) await click("下一案");
    }
    await click("回村");
    resume();
    await page.waitForFunction(() => document.documentElement.dataset.engine === "ready", null, { timeout: 30000 });
    console.log("PASS 村口推理三案各有唯一解，窄屏提示、错因、复盘和回村");
} finally {
    await browser.close();
}
