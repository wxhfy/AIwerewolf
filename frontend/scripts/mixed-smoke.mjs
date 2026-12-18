// Browser contract only. All table calls are intercepted, so no model or API key is needed.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseURL = process.env.WEB || "http://127.0.0.1:3001";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ baseURL, serviceWorkers: "block", reducedMotion: "reduce" });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.setDefaultTimeout(8000);
    const press = (name) => page.getByRole("button", { name, exact: true }).click();
    const invite = page.getByRole("checkbox", { name: /模型玩家/ });
    const creates = [], moves = [];
    let release;
    const hold = new Promise((resolve) => { release = resolve; });
    let capability = { model_opponent: true };
    let allow = false;
    const projection = {
        players: Array.from({ length: 9 }, (_, i) => ({
            seat: i + 1, name: "村民" + (i + 1), ...(i ? {} : { known: true, role: "Villager" }),
        })),
        human: 1, revision: 1, winner: null,
        events: [{ seq: 1, day: 1, phase: "DAY_VOTE", kind: "speech", actor: 3, text: "我投五号。", private: false }],
        prompt: { phase: "DAY_VOTE", kind: "VOTE", options: [{ id: "vote:5", type: "vote", target: 5 }] },
        model_opponent: { seat: 5, decisions: 1, fallbacks: 0 },
    };
    await page.route("**/api/v1/me", (r) => r.fulfill({ json: { user_id: "test", kind: "guest" } }));
    await page.route("**/api/v1/tables**", async (r) => {
        const path = new URL(r.request().url()).pathname;
        if (path.endsWith("/capabilities"))
            return capability ? r.fulfill({ json: capability }) : r.fulfill({ status: 404 });
        if (path.endsWith("/stream"))
            return r.fulfill({ contentType: "text/event-stream", body: "data: " + JSON.stringify(projection) + "\n\n" });
        if (path.endsWith("/moves")) {
            moves.push(r.request().postDataJSON());
            if (moves.length === 1) {
                await hold;
                return r.abort();
            }
            projection.revision++;
            const { option, speech } = moves.at(-1);
            if (option === "vote:5") projection.model_opponent.fallbacks++;
            else {
                const line = { day: 1, phase: "DAY_SPEECH", kind: "speech", private: false };
                const seq = projection.events.length + 1;
                projection.events.push(
                    { ...line, seq, actor: 1, addressed: 5, text: speech || "5号，你今天打算投谁？" },
                    { ...line, seq: seq + 1, actor: 5, text: "我还要听听三号怎么说。" },
                );
                projection.prompt.options = projection.prompt.options.filter((o) => o.type !== "ask");
                projection.model_opponent.decisions++;
            }
            return r.fulfill({ json: { revision: projection.revision } });
        }
        creates.push(r.request().postDataJSON());
        return allow ? r.fulfill({ json: { id: "mixed" } }) : r.fulfill({ status: 503, json: { detail: "暂不可用" } });
    });
    async function open() {
        await page.goto("/", { waitUntil: "networkidle" });
        await Promise.all([page.waitForResponse("**/tables/capabilities"), press("入座")]);
    }
    await open();
    await invite.waitFor();
    assert(!await invite.isChecked());
    await press("确认入座");
    await page.getByText("暂不可用").waitFor();
    assert.deepEqual(creates.at(-1), { mode: "play", count: 9 });
    await invite.check();
    await press("关闭");
    await Promise.all([page.waitForResponse("**/tables"), press("旁观")]);
    await page.getByText("暂不可用").waitFor();
    assert.deepEqual(creates.at(-1), { mode: "watch", count: 9 });
    for (capability of [null, { model_opponent: false }, { model_opponent: "false" }]) {
        await open();
        await page.waitForLoadState("networkidle");
        assert.equal(await invite.count(), 0);
        await press("确认入座");
        await page.getByText("暂不可用").waitFor();
        assert.deepEqual(creates.at(-1), { mode: "play", count: 9 });
    }
    capability = { model_opponent: true };
    const fit = async () => {
        for (const [width, height] of [[568, 320], [320, 568], [390, 844], [1440, 900]]) {
            await page.setViewportSize({ width, height });
            assert(await page.evaluate(() => [...document.querySelectorAll("html,dialog,.pickContent,.modelStatus")]
                .every((el) => el.scrollWidth <= el.clientWidth)), "overflow at " + width);
        }
    };
    await open();
    await invite.check();
    await press("村民");
    await fit();
    await press("确认入座");
    await page.getByText("暂不可用").waitFor();
    const setup = { mode: "play", count: 9, role: "Villager", model_opponent: true };
    assert.deepEqual(creates.at(-1), setup);
    assert(await invite.isChecked(), "不得在失败后自动改开普通桌");
    allow = true;
    await press("确认入座");
    const status = page.locator(".modelStatus");
    await status.waitFor();
    assert.match(await status.innerText(), /5 号/);
    assert.equal(await page.locator(".seat small:empty").count(), 8);
    await page.locator(".seat.legal").click();
    await page.locator(".actionBtns .goldBtn").click();
    await status.getByText(/等待牌桌回应/).waitFor();
    assert(await page.locator(".actionBtns .goldBtn").isDisabled());
    release();
    await page.locator(".offlineNotice").waitFor();
    await press("立即同步");
    await status.getByText(/接管 1 次/).waitFor();
    assert.deepEqual(moves, Array(2).fill({ revision: 1, option: "vote:5", speech: "" }));
    assert.deepEqual(creates.slice(-2), [setup, setup]);
    assert.equal(creates.length, 7);
    await fit();
    await page.reload();
    await status.getByText(/接管 1 次/).waitFor();
    // A free answer has no machine-readable pledge. It still opens the two follow-up turns.
    projection.prompt = { phase: "DAY_SPEECH", kind: "TALK", options: [
        { id: "talk", type: "talk", target: null },
        { id: "ask:5", type: "ask", target: 5 },
        { id: "press:5", type: "press", target: null },
    ] };
    await page.goto("/table/debate");
    const draft = page.locator("#talk:enabled");
    await draft.fill("我的草稿。");
    await page.locator(".seat.legal").click();
    await press("问 5 号投谁");
    await page.locator(".skip").click();
    await draft.waitFor();
    assert.equal(await draft.inputValue(), "我的草稿。");
    assert.equal(await page.getByText("跟票", { exact: true }).count(), 0);
    assert.match(await page.locator(".followUp").innerText(), /还可问 2 次/);
    await draft.fill("你想确认什么？");
    await press("继续追问");
    await page.locator(".skip").click();
    await draft.waitFor();
    assert.equal(moves.at(-1).option, "press:5");
    assert.match(await page.locator(".followUp").innerText(), /还可问 1 次/);
    assert.doesNotMatch(await page.locator(".commandPanel").innerText(), /undefined|报票|跟票/);
    assert.deepEqual(errors, []);
    console.log("Mixed desk OK: capability, opt-in, retry, fallback, reload and widths");
} finally {
    await browser.close();
}
