// Withhold the body until the real worker replies, independent of connection speed.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { chromium } from "playwright";

const asset = name => readFile(new URL("./dist/" + name, import.meta.url));
const page = (await asset("index.html")).toString();
const boundary = page.indexOf("<style>");
assert(boundary > 0 && Buffer.byteLength(page.slice(0, boundary)) < 2048);
const game = await asset("game.js");
const worker = await asset("worker.js");

async function check(browser, failOnce) {
    let attempts = 0;
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    const server = createServer(async (req, res) => {
        if (req.url === "/AIwerewolf/") {
            res.writeHead(200, { "content-type": "text/html;charset=utf-8" });
            res.write(page.slice(0, boundary));
            await gate;
            res.end(page.slice(boundary));
        } else if (req.url === "/AIwerewolf/worker.js" || req.url === "/AIwerewolf/game.js") {
            const isWorker = req.url.endsWith("worker.js");
            if (isWorker) attempts++;
            res.writeHead(isWorker && failOnce && attempts === 1 ? 503 : 200, {
                "content-type": "application/javascript", "cache-control": "no-store",
            });
            res.end(isWorker ? worker : game);
        } else {
            res.writeHead(404);
            res.end();
        }
    });
    const tab = await browser.newPage({ serviceWorkers: "block", reducedMotion: "reduce" });
    try {
        await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
        tab.setDefaultTimeout(10000);
        const errors = [];
        tab.on("pageerror", e => errors.push(e.message));
        await tab.goto("http://127.0.0.1:" + server.address().port + "/AIwerewolf/#/case/claims", { waitUntil: "commit" });
        // Before the body arrives Chromium may not schedule animation frames.
        await tab.waitForFunction(key => window.earlyEngine?.data?.[key], failOnce ? "error" : "ready", { polling: 25 });
        assert.equal(await tab.locator("#root").count(), 0);
        release();
        if (failOnce) await tab.getByRole("button", { name: "重新加载" }).click();
        await tab.getByRole("button", { name: "接手 1 号" }).click();
        await tab.waitForSelector("#talk:enabled");
        assert.equal(attempts, failOnce ? 2 : 1);
        assert.deepEqual(errors, []);
    } finally {
        release();
        await tab.close();
        server.close();
    }
}

const browser = await chromium.launch();
try {
    await check(browser, false);
    await check(browser, true);
    console.log("PASS 首段 HTML 启动规则，入座复用首个 Worker，提前失败时可重试");
} finally {
    await browser.close();
}
