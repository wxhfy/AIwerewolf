// Production build only. Exercise a real offline refresh and a lost acknowledgement.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch();
try {
    const ctx = await browser.newContext({
        baseURL: process.env.WEB || "http://127.0.0.1:3001",
        reducedMotion: "reduce",
    });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(15000);
    await page.goto("/", { waitUntil: "networkidle" });
    for (const name of ["入座", "预言家", "确认入座"])
        await page.getByRole("button", { name, exact: true }).click();
    await page.waitForURL("**/table/*");
    const id = new URL(page.url()).pathname.split("/").pop();
    const path = "/api/v1/tables/" + id;
    async function read() {
        const r = await ctx.request.get(path + "/stream");
        return JSON.parse((await r.text()).split("data: ")[1]);
    }

    await page.getByRole("button", { name: "开始", exact: true }).click();
    await page.locator(".seat.legal").first().waitFor();
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes", null, {
        timeout: 10000,
    });
    assert(
        await page.evaluate(async () => {
            const cache = await caches.open("moon-table-shell-v1");
            const keys = (await cache.keys()).map((r) => new URL(r.url).pathname);
            return (
                !keys.some((k) => k.startsWith("/api/")) &&
                keys.filter((k) => k.startsWith("/moon/portraits/")).length === 9
            );
        }),
    );
    await ctx.setOffline(true);
    await page.locator(".seat.legal").first().click();
    await page.locator(".actionBtns .goldBtn").click();
    await page
        .getByText(/待同步/)
        .first()
        .waitFor();
    await page.reload({ waitUntil: "domcontentloaded" });
    await page
        .getByText(/待同步/)
        .first()
        .waitFor();
    const faces = page.locator(".seat img.face");
    await faces.first().waitFor();
    assert.equal(await faces.count(), 9);
    await faces.evaluateAll((images) => Promise.all(images.map((image) => image.decode())));
    const moveTimes = [];
    await page.route("**/moves", async (route) => {
        moveTimes.push(Date.now());
        if (moveTimes.length === 1) {
            await route.fulfill({ status: 429, headers: { "Retry-After": "1" }, json: { detail: "busy" } });
        } else {
            await route.continue();
        }
    });
    await ctx.setOffline(false);
    await page
        .getByText(/稍后自动重试/)
        .first()
        .waitFor({ timeout: 5000 });
    await page.locator(".line.check.personal").first().waitFor();
    assert.equal(moveTimes.length, 2);
    assert(moveTimes[1] - moveTimes[0] >= 950, "must respect the retry window");
    await page.unroute("**/moves");
    assert.equal((await read()).revision, 1);
    assert.equal((await read()).events.filter((e) => e.kind === "check").length, 1);
    for (let i = 0; i < 20; i++) {
        await page.waitForSelector(
            ".talkForm input,.skip:enabled,.actionBtns button:enabled,.seat.legal:enabled",
        );
        if (await page.locator("#talk").count()) break;
        if (await page.locator(".skip:enabled").count()) await page.locator(".skip:enabled").click();
        else if (await page.locator(".actionBtns button:enabled").count())
            await page.locator(".actionBtns button:enabled").first().click();
        else await page.locator(".seat.legal").first().click();
    }
    const draft = "我想先听三号的理由。";
    await page.locator("#talk").fill(draft);
    await ctx.setOffline(true);
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#talk").waitFor();
    assert.equal(await page.locator("#talk").inputValue(), draft);
    await ctx.setOffline(false);
    await page.locator(".offlineNotice").waitFor({ state: "hidden" });
    let previous = (await read()).revision;
    await page.route(
        "**/moves",
        async (route) => {
            await route.fetch();
            await route.abort("failed");
        },
        { times: 1 },
    );
    await page.locator(".talkForm button").click();
    await page
        .getByText(/待同步/)
        .first()
        .waitFor();
    await page.reload({ waitUntil: "networkidle" });
    const next = await read();
    assert.equal(next.revision, previous + 1);
    assert.equal(next.events.filter((e) => e.text.includes(draft)).length, 1);
    assert.deepEqual(errors, []);
    console.log("offline refresh, pending move, draft and lost acknowledgement OK");
} finally {
    await browser.close();
}
