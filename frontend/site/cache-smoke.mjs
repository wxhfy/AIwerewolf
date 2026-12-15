// A normal reload may have the HTTP cache. A first visit must also work without it.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const assetsToShare = ["engine-0.bin", "engine-1.bin", "engine-2.bin", "engine-3.bin", "stdlib.bin", "decoder.wasm", "rules.zip"];
const browser = await chromium.launch();
try {
    const context = await browser.newContext();
    const counts = new Map();
    await context.route("**/*", async (route) => {
        const path = new URL(route.request().url()).pathname.split("/").at(-1);
        if (assetsToShare.includes(path)) {
            counts.set(path, (counts.get(path) || 0) + 1);
        }
        await route.continue();
    });
    const page = await context.newPage();
    await page.addInitScript(() => {
        // Deliver the last progress event after controllerchange, as on a busy main thread.
        const sw = navigator.serviceWorker;
        sw.addEventListener("message", function deferLast(event) {
            if (event.data?.type !== "moon-cache" || event.data.saved !== event.data.total) return;
            sw.removeEventListener("message", deferLast, true);
            event.stopImmediatePropagation();
            const dispatch = () => sw.dispatchEvent(new MessageEvent("message", {
                data: event.data, source: event.source,
            }));
            if (sw.controller) dispatch();
            else sw.addEventListener("controllerchange", dispatch, { once: true });
        }, true);
        window.saved = [];
        new MutationObserver(() => {
            const progress = document.documentElement?.dataset.offlineProgress;
            if (progress) window.saved.push(progress);
        }).observe(document, { subtree: true, attributes: true, attributeFilter: ["data-offline-progress"] });
    });
    await page.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    for (const path of assetsToShare) {
        assert.equal(counts.get(path), 1, path + " should not be downloaded twice");
    }
    await page.waitForFunction(() => {
        const [saved, total] = (document.documentElement.dataset.offlineProgress || "").split("/");
        return total && saved === total;
    }, null, { timeout: 5000 });
    const saved = await page.evaluate(() => window.saved);
    console.log("缓存进度", saved[0], saved.at(-1));
    await context.setOffline(true);
    await page.reload();
    await page.getByRole("link", { name: "七人选段" }).click();
    const faces = page.locator(".excerpt .seat img.face");
    await faces.first().waitFor();
    const portraits = await faces.evaluateAll(async (nodes) => {
        await Promise.all(nodes.map((node) => node.decode()));
        return nodes.map((node) => node.src);
    });
    const assets = await page.evaluate(async () => {
        const name = (await caches.keys()).find((key) => key.startsWith("moon-pages:"));
        return (await (await caches.open(name)).keys()).map((request) => request.url);
    });
    assert.equal(assets.some((url) => url.includes("/demo/") || url.endsWith(".mp4")), false);
    assert.equal(new Set(portraits).size, 7);
    assert.deepEqual(assets.filter((src) => src.includes("/moon/cast/")).sort(), portraits.sort());
    await page.getByRole("link", { name: "回村" }).click();
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 9);
    assert(saved.includes("1/" + assets.length) && saved.includes(assets.length + "/" + assets.length));
    console.log("PASS 仅缓存选段需要的七张人物小像，离线可解码，缓存进度完整");
    console.log("PASS 关闭 HTTP 缓存时引擎仅下载一次，断网重开可用");
    await context.close();

    const partial = await browser.newContext();
    await partial.route("**/moon/cast/*.webp", (route) => route.abort());
    const interrupted = await partial.newPage();
    await interrupted.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await interrupted.waitForFunction(() => document.documentElement.dataset.offlineReady === "no", null, {
        timeout: 15000,
    });
    assert.equal(await interrupted.evaluate(() => document.documentElement.dataset.engine), "ready");
    await interrupted.getByRole("button", { name: "旁观", exact: true }).click();
    await interrupted.locator(".seat").first().waitFor();
    console.log("PASS 离线资源中断后不会误报就绪，仍能在线开局");
    await partial.unrouteAll();
    await interrupted.reload();
    await interrupted.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    await partial.close();

    const retry = await browser.newPage();
    let failLast;
    const hold = new Promise(resolve => { failLast = resolve; });
    let firstPartRequests = 0;
    await retry.route("**/engine-1.bin", async route => {
        firstPartRequests++;
        await route.continue();
    });
    await retry.route("**/engine-0.bin", async route => {
        await hold;
        await route.abort();
    }, { times: 1 });
    await retry.goto(process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/");
    await retry.evaluate(async () => {
        const until = performance.now() + 20000;
        while (performance.now() < until) {
            const key = (await caches.keys()).find(name => name.startsWith("moon-boot:"));
            if (key && await (await caches.open(key)).match("./engine-1.bin")) return;
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        throw new Error("First verified part was never saved");
    });
    failLast();
    await retry.waitForFunction(() => document.documentElement.dataset.engine === "failed", null, { timeout: 15000 });
    await retry.getByRole("button", { name: "旁观", exact: true }).click();
    await retry.locator(".seat").first().waitFor();
    assert.equal(firstPartRequests, 1);
    console.log("PASS 首次中断原页重试，复用已校验的引擎分片");
} finally {
    await browser.close();
}
