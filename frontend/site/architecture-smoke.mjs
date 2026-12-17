// Readers must see the entire design without booting the game or enabling JavaScript.
import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const guide = new URL("architecture/", base);
const root = new URL("../../", import.meta.url);
const source = "https://github.com/wxhfy/AIwerewolf/blob/main/";
const paths = ["pages", "table", "debate", "model", "analysis", "recovery"];
const read = name => readFileSync(new URL(name, root), "utf8");
const html = read("docs/architecture/system-architecture.html");
assert.doesNotMatch(read("frontend/site/dist/sw.js").split("\n", 1)[0], /architecture\//);
assert.equal(read("frontend/site/dist/architecture/index.html"), html);
assert.ok(html.includes('id="overview"'), "Missing first-screen architecture diagram");
const svg = read("docs/assets/system-overview.svg").trim();
assert.ok(html.includes(svg), "Keep the GitHub diagram in sync with the offline guide");
for (const path of ["README.md", "docs/README.md", "docs/architecture/README.md"]) {
    assert.ok(read(path).includes("system-layers.svg"), path);
}
assert.ok(html.includes(read("docs/assets/system-layers.svg").trim()));
const browser = await chromium.launch();
try {
    for (const width of [320, 390, 768, 1024, 1440]) {
        const page = await browser.newPage({ viewport: { width, height: 850 }, javaScriptEnabled: false });
        page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 6000);
        const errors = [], resources = [];
        page.on("pageerror", err => errors.push(err.message));
        page.on("request", req => resources.push(req.url().split("#")[0]));
        const response = await page.goto(guide.href);
        assert.equal(response.status(), 200);
        const map = page.locator(width < 900 ? "#compact" : "#overview");
        const layers = page.locator("#layered");
        const box = await layers.boundingBox();
        assert.ok(box && box.y < 50 && box.y + box.height <= 850 && box.width > width * .7, "Show the diagram before navigation");
        const labels = await layers.textContent();
        for (const name of ["表现层", "接入层", "应用层", "领域与智能体层", "存储与消息层", "可观测层",
            "Redis", "PostgreSQL", "Kafka", "Grafana", "Prometheus", "Loki", "GitHub Pages"]) {
            assert.ok(labels.includes(name), name);
        }
        const text = await map.textContent();
        for (const term of ["IndexedDB", "FastAPI", "PostgreSQL", "Agent Harness", "Track B", "Track C"]) {
            assert.ok(text.includes(term), term);
        }
        assert.ok(await page.locator("#problems tbody tr").count() >= 6);
        assert.equal(await page.locator("article").count(), paths.length);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), String(width));
        const links = await page.locator("article a, #problems a, #boundaries a").evaluateAll(nodes => nodes.map(node => node.href));
        for (const link of links) {
            if (link.startsWith(guide.href + "#")) continue;
            assert.ok(link.startsWith(source), link);
            assert.ok(statSync(new URL(link.slice(source.length), root)).isFile(), link);
        }
        for (const path of paths) {
            const article = page.locator("article#" + path);
            assert.equal(await article.locator("li a").count(), 4);
            assert.equal(await article.locator("a").count(), 6);
            await map.locator('a[href="#' + path + '"]').first().click();
            await page.waitForURL(guide + "#" + path);
            assert.ok(Math.abs((await article.boundingBox()).y) < 850);
        }
        await page.goBack();
        await page.waitForURL(guide + "#analysis");
        await page.goForward();
        await page.waitForURL(guide + "#recovery");
        assert.deepEqual(resources, [guide.href]);
        assert.deepEqual(errors, []);
        await page.close();
    }
    console.log("Architecture: no-JS overview, six linked flows, failure cases, source links, mobile and desktop passed");
} finally {
    await browser.close();
}
