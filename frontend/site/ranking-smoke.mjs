import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch({
    channel: process.env.CHROME_CHANNEL || undefined,
});
try {
    const page = await browser.newPage();
    const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
    const calls = [];
    page.on("request", (req) => calls.push(req.url()));
    await page.goto(new URL("ranking/", base).href);
    assert.doesNotMatch(
        await page.locator("main").textContent(),
        /题库|单步投票|答题/,
    );
    const groups = page.locator("section.results");
    assert.equal(await groups.count(), 3);
    for (const group of await groups.all()) {
        await group.locator("summary").click();
        const rows = async (selector) =>
            group
                .locator(selector + " tbody tr")
                .evaluateAll((rs) =>
                    rs.map((r) =>
                        Array.from(r.cells, (c) => c.textContent.trim()),
                    ),
                );
        const games = await rows("details table");
        const scores = await rows(".scores");
        assert.equal(games.length, 6);
        assert.equal(new Set(scores.map((r) => r[0])).size, 3);
        assert.equal(scores.length, 3);
        for (const [name, points, record, rate, wolves, villagers] of scores) {
            for (const [other] of scores)
                if (other !== name)
                    assert.equal(
                        games.filter(([w, v]) => w === name && v === other)
                            .length,
                        1,
                    );
            const win = games.filter(
                ([w, v, side]) =>
                    (side === "狼人" && w === name) ||
                    (side === "好人" && v === name),
            );
            assert.equal(+points, win.length);
            assert.equal(
                record,
                win.length + " 胜 " + (4 - win.length) + " 负",
            );
            assert.equal(rate, win.length * 25 + "%");
            assert.equal(+wolves, win.filter((g) => g[0] === name).length);
            assert.equal(+villagers, win.filter((g) => g[1] === name).length);
        }
        assert.equal(
            scores.reduce((n, r) => n + Number(r[1]), 0),
            6,
        );
    }
    for (const width of [390, 960]) {
        await page.setViewportSize({ width, height: 800 });
        assert.ok(
            await page.evaluate(
                () => document.documentElement.scrollWidth <= innerWidth,
            ),
        );
    }
    assert.ok(
        calls.every((url) => url.startsWith(new URL("ranking/", base).href)),
    );
} finally {
    await browser.close();
}
