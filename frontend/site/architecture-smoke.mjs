// The guide must work at the Pages subpath without booting or caching the game.
import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const guide = new URL("architecture/", base);
const root = new URL("../../", import.meta.url);
const source = "https://github.com/wxhfy/AIwerewolf/blob/main/";
const paths = ["pages", "table", "debate", "model", "analysis", "recovery"];
const sw = readFileSync(new URL("dist/sw.js", import.meta.url), "utf8");
assert.doesNotMatch(sw.split("\n", 1)[0], /architecture\//);
assert.equal(
    readFileSync(new URL("dist/architecture/index.html", import.meta.url), "utf8"),
    readFileSync(new URL("docs/architecture/system-architecture.html", root), "utf8"),
);
const browser = await chromium.launch();
try {
    for (const width of [360, 1280]) {
        const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: "reduce" });
        page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 6000);
        const errors = [], resources = [];
        page.on("pageerror", err => errors.push(err.message));
        page.on("request", req => resources.push(req.url().split("#")[0]));
        const response = await page.goto(guide + "#model");
        assert.equal(response.status(), 200);
        const selected = page.locator('nav [aria-pressed="true"]');
        const buttons = page.getByRole("navigation").getByRole("button");
        assert.equal(await buttons.count(), paths.length);
        assert.equal(await selected.innerText(), "模型房");
        for (const [i, path] of paths.entries()) {
            await buttons.nth(i).click();
            await page.waitForURL(guide + "#" + path);
            await buttons.nth(i).and(selected).waitFor();
            assert.equal(await page.locator("article li a").count(), 4);
            const links = await page.locator("article a").evaluateAll(nodes => nodes.map(node => node.href));
            assert.equal(links.length, 6);
            for (const link of links) {
                assert.ok(link.startsWith(source), link);
                assert.ok(statSync(new URL(link.slice(source.length), root)).isFile(), link);
            }
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), path);
        }
        await page.goBack();
        await buttons.nth(4).and(selected).waitFor();
        await page.goForward();
        await buttons.nth(5).and(selected).waitFor();
        assert.deepEqual(resources, [guide.href]);
        assert.deepEqual(errors, []);
        await page.close();
    }
    console.log("Architecture: six flows, source links, history, mobile and standalone delivery passed");
} finally {
    await browser.close();
}
