// A normal reload may have the HTTP cache. A first visit must also work without it.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { chromium } from "playwright";

const base = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const dist = new URL("dist/", import.meta.url);
async function verifyCache(page) {
    const cached = await page.evaluate(async () => {
        const name = (await caches.keys()).find(key => key.startsWith("moon-pages:"));
        const cache = await caches.open(name);
        return Promise.all((await cache.keys()).map(async request => {
            const response = await cache.match(request);
            if (request.url.endsWith(".txt") && !response.headers.get("Content-Type")?.startsWith("text/plain"))
                throw new Error("离线许可文件应为纯文本");
            const bytes = await response.arrayBuffer();
            const digest = await crypto.subtle.digest("SHA-256", bytes);
            return [request.url, btoa(String.fromCharCode(...new Uint8Array(digest)))];
        }));
    });
    for (const [url, digest] of cached) {
        const file = url.slice(base.length);
        assert(!file.endsWith(".pack"), "拆包后不应再保存整包");
        assert.equal(digest, createHash("sha256").update(readFileSync(new URL(file, dist))).digest("base64"), file);
    }
    return cached.map(([url]) => url).sort();
}

const browser = await chromium.launch();
try {
    const context = await browser.newContext();
    const runtimeRequests = [];
    const installRequests = [];
    context.on("request", request => {
        if (request.serviceWorker()) installRequests.push(request.url());
        if (/pyodide|stdlib|rules\.zip|\.(?:bin|wasm)$/.test(request.url())) runtimeRequests.push(request.url());
    });
    // Disable the HTTP cache. Even on a first visit, offline playback must work.
    await context.route("**/*", route => route.continue());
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
    await page.goto(base);
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    assert.deepEqual(runtimeRequests, [], "Pages must not load a Python runtime");
    assert(installRequests.includes(base), "离线安装应复用首次导航地址");
    assert(installRequests.length <= 14, "离线安装最多 14 个请求，实际 " + installRequests.length);
    const packs = installRequests.filter(url => url.endsWith(".pack")).sort();
    assert.deepEqual(packs, ["cast.pack", "seats.pack", "sky.pack"].map(name => base + name));
    for (const url of packs) assert(readFileSync(new URL(url.slice(base.length), dist)).length <= 400 * 1024);
    assert(!installRequests.some(url => /\/(portraits|cast)\//.test(url)), "头像应由资源包提供");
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
    const assets = await verifyCache(page);
    assert.equal(assets.some((url) => url.includes("/demo/") || url.endsWith(".mp4")), false);
    assert.equal(new Set(portraits).size, 7);
    assert.deepEqual(assets.filter((src) => src.includes("/moon/cast/")).sort(), portraits.sort());
    await page.getByRole("link", { name: "回村" }).click();
    await page.getByRole("button", { name: "旁观", exact: true }).click();
    await page.locator(".seat").first().waitFor();
    assert.equal(await page.locator(".seat").count(), 9);
    assert(saved.includes("1/" + assets.length) && saved.includes(assets.length + "/" + assets.length));
    console.log("PASS 仅缓存选段需要的七张人物小像，离线可解码，缓存进度完整");
    console.log("PASS 无需 Python 运行时，关闭 HTTP 缓存后断网重开可用");
    await context.close();

    // 一个包尚未到达时，其余包可以分别入缓存，不能提前宣布离线可用。
    const slow = await browser.newContext();
    let release;
    const paused = new Promise(resolve => { release = resolve; });
    await slow.route("**/cast.pack", async route => {
        await paused;
        await route.continue();
    });
    const waiting = await slow.newPage();
    try {
        await waiting.goto(base);
        await waiting.waitForFunction(async () => {
            const [key] = await caches.keys();
            if (!key) return false;
            const cache = await caches.open(key);
            return !!(await cache.match("./moon/portraits/1.webp")) && !!(await cache.match("./moon/sunrise.webp"));
        });
        await waiting.waitForFunction(() => parseInt(document.documentElement.dataset.offlineProgress, 10) > 11);
        const state = await waiting.evaluate(() => ({ ...document.documentElement.dataset }));
        assert.notEqual(state.offlineReady, "yes");
        const [n, total] = state.offlineProgress.split("/").map(Number);
        assert(n > 11 && n < total);
        await waiting.getByRole("button", { name: "旁观", exact: true }).click();
        await waiting.locator(".seat").first().waitFor();
    } finally {
        release();
    }
    await waiting.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    assert.deepEqual(await verifyCache(waiting), assets);
    await slow.close();
    console.log("PASS 单包慢传时其他资源先保存，可继续开局，全部校验后才报告就绪");

    // Corrupt one byte without changing the length. A size-only check must not suffice.
    const stale = await browser.newContext();
    const corrupt = readFileSync(new URL("seats.pack", dist));
    corrupt[0] ^= 1;
    const transfers = [];
    stale.on("request", request => { if (request.serviceWorker()) transfers.push(request.url()); });
    // 最后一包失效时，其余下载都已结束。先扣住补图请求，验证无需等第一张传完。
    let breakPack;
    const last = new Promise(resolve => { breakPack = resolve; });
    await stale.route("**/seats.pack", async route => {
        await last;
        await route.fulfill({ body: corrupt });
    });
    const repaired = await stale.newPage();
    try {
        await repaired.goto(base);
        const seatCount = assets.filter(url => /\/portraits\/|\/dawn\.webp$/.test(url)).length;
        await repaired.waitForFunction(expected => document.documentElement.dataset.offlineProgress === expected,
            (assets.length - seatCount) + "/" + assets.length);
        // Chromium 可能自行限制低优先级网络请求，直接在安装器的 fetch 入口计数。
        const worker = stale.serviceWorkers()[0];
        await worker.evaluate(() => {
            const fetchAsset = self.fetch.bind(self);
            const blocked = new Promise(resolve => { self.resume = resolve; });
            self.waiting = 0;
            self.fetch = async (url, init) => {
                const first = ++self.waiting === 1;
                await blocked;
                if (first && init.signal instanceof AbortSignal) {
                    self.timedOut = url;
                    throw new DOMException("Simulated timeout", "TimeoutError");
                }
                return fetchAsset(url, init);
            };
        });
        breakPack();
        const parallel = await worker.evaluate(async () => {
            for (let i = 0; i < 100 && self.waiting < 4; i++)
                await new Promise(resolve => setTimeout(resolve, 50));
            self.resume();
            return self.waiting;
        });
        assert.equal(parallel, 4, "最后一包失败也应复用四个空闲下载位置");
    } finally {
        breakPack();
    }
    await repaired.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    const timedOut = await stale.serviceWorkers()[0].evaluate(() => self.timedOut);
    assert(timedOut && transfers.includes(timedOut), "补图需有超时限制，超时后重新取回并校验");
    assert(transfers.includes(base + "seats.pack") && transfers.includes(base + "moon/portraits/1.webp"));
    assert(!transfers.some(url => url.includes("/cast/") || url.endsWith("/sunrise.webp")));
    assert.deepEqual(await verifyCache(repaired), assets);
    await stale.close();

    const upgrade = await browser.newContext();
    const upgraded = await upgrade.newPage();
    await upgraded.goto(base + "licenses.txt");
    await upgraded.evaluate(async base => {
        const prior = await caches.open("moon-pages:" + base + ":old");
        await prior.add(base + "moon/portraits/1.webp");
        await prior.put(base + "moon/portraits/2.webp", new Response("outdated"));
    }, base);
    const updates = [];
    upgrade.on("request", request => { if (request.serviceWorker()) updates.push(request.url()); });
    await upgraded.goto(base);
    await upgraded.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    assert(!updates.some(url => url.endsWith(".pack")) && !updates.includes(base + "moon/portraits/1.webp"));
    assert(updates.includes(base + "moon/portraits/2.webp"));
    assert.deepEqual(await verifyCache(upgraded), assets);
    await upgrade.close();
    console.log("PASS 单包同长度损坏只补该组，升级只复用已校验的旧文件，每项与构建产物一致");

    const partial = await browser.newContext();
    await partial.route("**/cast.pack", route => route.abort());
    await partial.route("**/moon/cast/*.webp", route => route.abort());
    const interrupted = await partial.newPage();
    await interrupted.goto(base);
    await interrupted.waitForFunction(() => document.documentElement.dataset.offlineReady === "no", null, {
        timeout: 15000,
    });
    assert.equal(await interrupted.evaluate(() => document.documentElement.dataset.engine), "ready");
    await interrupted.getByRole("button", { name: "旁观", exact: true }).click();
    await interrupted.locator(".seat").first().waitFor();
    console.log("PASS 离线资源中断后不会误报就绪，仍能在线开局");
    await partial.unrouteAll();
    const retained = await verifyCache(interrupted);
    assert(retained.length && retained.length < assets.length);
    // 同版残留也可能损坏，验证仅跳过内容仍匹配的文件。
    const damaged = retained.pop();
    await interrupted.evaluate(async url => {
        const [key] = await caches.keys();
        const cache = await caches.open(key);
        await cache.put(url, new Response("stale"));
    }, damaged);
    const retried = [];
    partial.on("request", request => { if (request.serviceWorker()) retried.push(request.url()); });
    await interrupted.reload();
    await interrupted.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    const requested = url => url === base + "index.html" ? base : url;
    assert(retried.includes(requested(damaged)), "恢复安装必须重新获取损坏的同版文件");
    assert(!retried.some(url => url.endsWith(".pack") || retained.map(requested).includes(url)),
        "恢复同版安装时不应重新传输已校验的资源");
    assert.deepEqual(await verifyCache(interrupted), assets);
    await partial.close();
    console.log("PASS 同版中断后刷新，只补缺失或损坏的文件");

    const retry = await browser.newPage();
    await retry.route("**/worker.js", route => route.abort(), { times: 1 });
    await retry.goto(base);
    await retry.waitForFunction(() => document.documentElement.dataset.engine === "failed", null, { timeout: 15000 });
    await retry.getByRole("button", { name: "旁观", exact: true }).click();
    await retry.locator(".seat").first().waitFor();
    console.log("PASS 首次中断原页重试，正常开局");
} finally {
    await browser.close();
}
