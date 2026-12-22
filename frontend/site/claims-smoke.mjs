// Enter through a public challenge link. Only the player can start or advance a saved game.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const root = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const context = await browser.newContext({ viewport: { width: 320, height: 640 }, reducedMotion: "reduce" });
    const page = await context.newPage();
    page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 20000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const button = name => page.getByRole("button", {name, exact:true});
    const click = name => button(name).click();
    const saves = () => page.evaluate(() => {
        const key = Object.keys(localStorage).find(k => k.startsWith("moon.tables."));
        return key ? JSON.parse(localStorage.getItem(key)).map(entry => entry.id) : [];
    });
    await page.goto(root + "#/case/claims");
    const preview = page.getByRole("dialog", {name:/两位预言家/});
    await preview.waitFor();
    assert.deepEqual(await saves(), []);
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    assert(await preview.evaluate(el => el.scrollWidth <= el.clientWidth));
    await page.context().setOffline(true);
    await click("关闭");
    await click("村口推理");
    await page.getByRole("link", {name:/两位预言家/}).click();
    await preview.waitFor();
    assert.deepEqual(await saves(), []);
    await click("接手 1 号");
    await page.locator("#talk:enabled").waitFor();
    const opening = page.url();
    assert.match(opening, /#\/table\/[a-f0-9-]{36}$/);
    assert.deepEqual(await saves(), [opening.split("/").at(-1)]);
    await click("笔记");
    await click("公开报验簿 · 2 条");
    const book = page.getByRole("dialog", {name:"公开报验簿"});
    assert.match(await book.innerText(), /6 号报 3 号金水/);
    assert.match(await book.innerText(), /7 号报 5 号查杀/);
    assert.doesNotMatch(await book.innerText(), /亮牌核对|你投了|报验相符/);
    await book.getByRole("button", {name:"关闭"}).click();
    await click("记事");
    await page.locator(".seat").nth(6).click();
    await click("问5号查杀");
    await click("当面问 7 号");
    await page.locator(".followUp").waitFor();
    await page.reload();
    await page.locator(".followUp").waitFor();
    assert.match(await page.locator(".announcement p").innerText(), /5号的查杀是我报的/);
    const other = await page.context().newPage();
    await other.goto(root + "#/case/claims");
    await other.getByRole("button", {name:"接手 1 号"}).click();
    await other.locator("#talk:enabled").waitFor();
    assert.notEqual(other.url(), opening);
    assert.equal((await saves()).length, 2);
    assert.equal(await other.locator(".followUp").count(), 0);
    assert.equal(page.url(), opening);
    await other.close();
    // Withhold the first vote from the sheriff and play out the very same offline save.
    await page.getByLabel("追问对象").selectOption("6");
    await click("问3号金水");
    await click("继续追问");
    await page.getByText(/3号的金水是我发的/).first().waitFor();
    let ballots = 0;
    for (let i = 0; i < 90; i++) {
        await page.locator(".skip:enabled, .seat.legal:enabled, #talk:enabled, .hearingPass:enabled, .ending, .issue").first().waitFor();
        if (await page.locator(".ending").count()) break;
        if (await page.locator(".skip:enabled").count()) await page.locator(".skip").click();
        else if (await page.locator("#talk:enabled").count()) {
            await page.locator("#talk").fill(ballots ? "过。" : "先不跟票。我怀疑6号。");
            await click("结束发言");
        } else if (await page.locator(".hearingPass:enabled").count()) await click("不接话，直接投票");
        else if (await page.locator(".seat.legal:enabled").count()) {
            const vote = ballots++ ? page.locator(".seat.legal:enabled").first() : page.locator(".seat").nth(5);
            await vote.click();
            await page.locator(".actionBtns .goldBtn:enabled").click();
        } else assert.fail("Practice could not advance");
    }
    assert(ballots > 0);
    assert.match(await page.locator(".announcer").innerText(), /阵营获胜/);
    await click("票型");
    assert(await page.locator(".voteTrial").count());
    await click("笔记");
    const openBook = page.getByRole("button", {name:/公开报验簿/});
    await openBook.click();
    const verdicts = book.locator("summary");
    assert.match(await verdicts.nth(0).innerText(), /6 号是狼人.*3 号是狼人.*报验不符/s);
    assert.match(await verdicts.nth(1).innerText(), /7 号是预言家.*5 号是狼人.*报验相符/s);
    await verdicts.nth(1).click();
    assert.match(await book.innerText(), /首轮有 5 人投了 5 号，你投了 6 号/);
    assert(await book.evaluate(el => el.scrollWidth <= el.clientWidth));
    await book.getByRole("button", {name:"回听这句"}).click();
    await openBook.click();
    assert.doesNotMatch(await book.innerText(), /号是狼人|号是预言家|亮牌核对|你投了|报验相符/);
    assert.deepEqual(errors, []);
    console.log("PASS 两位预言家，公开链接、明确接手、断网答复和独立存档");
} finally {
    await browser.close();
}
