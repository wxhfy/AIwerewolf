// Slow CSS/JS must not leave a flash of bare text, or a dead screen after a network failure.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ reducedMotion: "reduce" });
    page.setDefaultTimeout(6000);
    let resume;
    const gate = new Promise((resolve) => { resume = resolve; });
    await page.route(/\/game\.(css|js)$/, async route => {
        await gate;
        await route.continue();
    });
    await page.clock.install();
    await page.goto(base, { waitUntil: "commit" });
    const status = page.locator("#arrival").getByRole("status");
    await status.waitFor({ timeout: 2500 });
    for (const [width, height] of [[1440, 900], [320, 568]]) {
        await page.setViewportSize({ width, height });
        const rect = await page.locator("#lights").boundingBox();
        assert(Math.abs(rect.x + rect.width / 2 - width / 2) < 2);
        assert(Math.abs(rect.y + rect.height / 2 - height / 2) < height * 0.18);
        assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
        assert(rect.width >= Math.min(640, width * .88));
        assert(await page.locator("#arrival").evaluate(el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight + 1));
    }
    const lit = page.locator("#lights [data-lit]");
    await page.clock.fastForward(53000);
    assert.equal(await page.locator("#arrivalText").innerText(), "加载中", "慢连接仍在传输时不应误报失败");
    assert(await page.getByRole("button", { name: "重新加载" }).isVisible());
    assert(await page.getByRole("progressbar").isVisible());
    await lit.click();
    assert.match(await status.innerText(), /连中 1 盏/);
    const solve = async () => {
        const origin = Number(await lit.getAttribute("data-key"));
        const clues = await page.locator("#trail b").allTextContents();
        assert(clues.length);
        const announcement = page.locator('#trail[aria-live="polite"][aria-atomic="true"]');
        assert.equal(await announcement.count(), 1);
        const instruction = await announcement.textContent();
        assert(instruction.includes("红灯起点 " + origin + " 号"));
        assert(clues.every(clue => instruction.includes(clue)));
        return clues.reduce((seat, clue) =>
            (seat - 1 + (clue.startsWith("左") ? -1 : 1) * Number(clue[1]) + 5) % 5 + 1, origin);
    };
    for (let i = 2; i <= 5; i++) {
        await page.keyboard.press(String(await solve()));
        assert((await status.innerText()).includes("连中 " + i + " 盏"));
    }
    assert.match(await status.innerText(), /守村成功/);
    await page.keyboard.press(String(await solve() % 5 + 1));
    assert.match(await status.innerText(), /最佳 5/);
    resume();
    await page.getByRole("button", { name: "进入月隐村" }).click();
    await page.getByRole("button", { name: "追狼灯阵" }).click();
    assert.match(await status.innerText(), /最佳 5/);
    await page.getByRole("button", { name: "去破警徽案" }).click();
    await page.locator(".excerpt").waitFor();
    await page.getByRole("link", { name: "回村" }).click();
    await page.getByRole("button", { name: "追狼灯阵" }).click();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "入座", exact: true }).click();
    await page.close();
    for (const file of ["game.js", "game.css"]) {
        const retry = await browser.newPage();
        await retry.route("**/" + file, route => route.abort(), { times: 1 });
        // A stalled title must not block recovery after the stylesheet or script fails.
        let releaseTitle;
        const artwork = new Promise(resolve => { releaseTitle = resolve; });
        await retry.route("**/moon/title.webp", async route => {
            await artwork;
            await route.continue();
        });
        const reload = retry.getByRole("button", { name: "重新加载" });
        try {
            await retry.goto(base, { waitUntil: "commit" });
            await reload.waitFor({ timeout: 3000 });
        } finally {
            releaseTitle();
        }
        await reload.click({ timeout: 3000 });
        await retry.locator(".heroActions").waitFor();
        await retry.close();
    }
    // A privacy setting must not strand the visitor behind the loading screen.
    for (const storage of ["localStorage", "indexedDB"]) {
        const tab = await browser.newPage({
            viewport: { width: 320, height: 568 }, reducedMotion: "reduce", serviceWorkers: "block",
        });
        tab.setDefaultTimeout(5000);
        const errors = [];
        tab.on("pageerror", error => errors.push(error.message));
        await tab.addInitScript(key => {
            Object.defineProperty(window, key, {
                get() { throw new DOMException("Unavailable", "SecurityError"); },
            });
        }, storage);
        await tab.goto(base);
        const button = name => tab.getByRole("button", { name, exact: true });
        await button("开启音效").click();
        await button("入座").click();
        await button("确认入座").click();
        if (storage === "localStorage") {
            await button("开始").click();
            await tab.locator(".navBack").click();
        } else {
            const error = tab.getByRole("alert").filter({ hasText: "本地存储" });
            await error.waitFor();
            assert(await error.evaluate(el => {
                const box = el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
            }), "小屏确认入座后可见存储错误");
            await tab.keyboard.press("Escape");
        }
        await tab.getByRole("link", { name: "七人选段" }).click();
        await tab.locator(".excerpt").waitFor();
        assert.deepEqual(errors, []);
        await tab.close();
    }
    const small = await browser.newPage({
        viewport: { width: 320, height: 568 }, isMobile: true, hasTouch: true, reducedMotion: "reduce",
    });
    await small.goto(base);
    for (const count of [8, 9, 10, 12]) {
        await small.getByRole("button", { name: new RegExp("^" + count + " 人") }).tap();
        await small.getByRole("button", { name: "入座", exact: true }).tap();
        const confirm = small.getByRole("button", { name: "确认入座" });
        await confirm.waitFor();
        const visible = () => confirm.evaluate(el => {
            const box = el.getBoundingClientRect();
            const dialog = el.closest("dialog").getBoundingClientRect();
            return box.top >= dialog.top && box.bottom <= dialog.bottom && box.bottom <= innerHeight;
        });
        assert(await visible(), count + " 人初次打开即可确认入座");
        await small.locator(".pickRoles button").last().tap();
        assert(await visible(), count + " 人选择最后一个身份后仍能确认入座");
        await small.keyboard.press("Escape");
    }
    await small.close();
    const failed = await browser.newPage({ serviceWorkers: "block", reducedMotion: "reduce" });
    failed.setDefaultTimeout(5000);
    await failed.route("**/worker.js", route => route.abort(), { times: 1 });
    await failed.goto(base);
    await failed.waitForFunction(() => document.documentElement.dataset.engine === "failed");
    await failed.getByRole("button", { name: "追狼灯阵" }).click();
    assert.match(await failed.locator("#arrivalText").innerText(), /中断.*入座/);
    assert(!await failed.locator("#arrival progress").isVisible());
    await failed.keyboard.press("Escape");
    await failed.getByRole("button", { name: "旁观", exact: true }).click();
    await failed.locator(".seat").first().waitFor();
    await failed.close();
    console.log("PASS 存储受限时仍可进村、小屏确认可见、灯阵指令和加载失败可恢复");
    console.log("PASS 脚本与样式未到也能居中显示，断网失败后可重试");
} finally {
    await browser.close();
}
