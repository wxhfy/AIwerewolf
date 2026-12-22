// Real UI and IndexedDB. Only the shuffle seed is pinned; the outcome is played, not injected.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
async function play(seed, role, width) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, reducedMotion: "reduce" });
    page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 20000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.addInitScript((value) => {
        const random = crypto.getRandomValues.bind(crypto);
        crypto.getRandomValues = (values) =>
            values instanceof Uint32Array && values.length === 1 ? values.fill(value) : random(values);
    }, seed);
    const button = (name) => page.getByRole("button", { name, exact: true });
    const click = (name) => button(name).click();
    const seat = (n) =>
        page
            .locator(".seat")
            .nth(n - 1)
            .click();
    const confirm = () => page.locator(".actionBtns .goldBtn:enabled").click();
    const draft = page.locator("#talk:enabled");
    const log = page.locator(".logBody");
    const fit = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    async function reach(selector) {
        for (let i = 0; i < 90; i++) {
            await page
                .locator(".skip:enabled, .seat.legal:enabled, #talk:enabled, .actionBtns :enabled, .hearingPass:enabled, .ending, .issue")
                .first()
                .waitFor();
            if (await page.locator(selector).count()) return;
            if (await page.locator(".skip:enabled").count()) await page.locator(".skip").click();
            else if (await draft.count()) {
                await draft.fill("过。");
                await click("结束发言");
            } else if (await button("不上警").count()) await click("不上警");
            else if (await page.locator(".hearingPass:enabled").count()) await click("不接话，直接投票");
            else if (await page.locator(".seat.legal:enabled").count()) {
                await page.locator(".seat.legal:enabled").first().click();
                await confirm();
            } else assert.fail("未能推进到 " + selector);
        }
        assert.fail("超出行动次数");
    }
    await page.goto(url);
    await page.waitForFunction(() => document.documentElement.dataset.offlineReady === "yes");
    for (const name of ["入座", role, "确认入座", "开始"]) await click(name);
    if (seed === 0 && role === "村民") {
        await reach("#talk:enabled");
        await seat(7);
        await click("问5号查杀");
        assert.equal(await draft.inputValue(), "要是5号翻好人，查杀怎么说？");
        await fit();
        await click("当面问 7 号");
        await reach(".followUp");
        assert.match(await page.locator(".announcement p").innerText(), /5号的查杀是我报的/);
        await page.getByLabel("追问对象").selectOption("6");
        await click("问3号金水");
        assert.equal(await draft.inputValue(), "要是3号翻狼，金水怎么说？");
        await click("继续追问");
        await reach(".followUp");
        assert.match(await page.locator(".announcement p").innerText(), /3号的金水是我发的/);
        await fit();
        assert.deepEqual(errors, []);
        console.log("PASS 两次当面核对查杀和金水", width);
        await page.close();
        return;
    }
    if (role === "狼人") {
        await reach(".council");
        const target = page.getByLabel("密议目标");
        await target.selectOption("plot:2");
        await click("听听队友");
        await reach(".council");
        assert.equal(await log.locator(".whisper").count(), 3);
        await click("发金水");
        await page.getByLabel("悍跳队友").selectOption("6");
        await target.selectOption("gold:6:1");
        assert.equal(await target.inputValue(), "gold:6:1");
        await fit();
        await click("安排悍跳");
        await page.getByLabel("悍跳队友").selectOption("6");
        await target.selectOption("bluff:6:3");
        await fit();
        await click("约定战术");
        await reach(".seat.legal:enabled");
        assert.equal(await log.locator(".whisper.personal").count(), 5);
        assert.equal(await log.getByText("提议夜袭", { exact: true }).count(), 0);
        await click("笔记");
        assert.equal(await page.getByRole("button", {name:/公开报验簿/}).count(), 0, "密议不能提前显示");
        await click("记事");
        await page.context().setOffline(true);
        await page.reload();
        await page.locator(".seat.legal:enabled").first().waitFor();
        assert.equal(await page.locator(".council").count(), 0);
        assert.equal(await log.locator(".whisper.personal").count(), 5);
        await seat(2);
        await confirm();
        await reach("#talk:enabled");
        assert.match(await log.innerText(), /狼队决定夜袭 2 号/);
        await draft.fill("过。");
        await click("结束发言");
        await reach(".turnRow");
        assert.match(await log.innerText(), /我跳预言家，查杀3号/);
        assert.equal(await log.locator(".line.speech").filter({ hasText: "狼队密议" }).count(), 0);
        await click("笔记");
        const ledger = page.getByRole("button", {name:/公开报验簿/});
        await ledger.click({timeout:5000});
        const book = page.getByRole("dialog", {name:"公开报验簿"});
        await book.waitFor();
        assert.match(await book.innerText(), /6 号报 3 号查杀/);
        assert.doesNotMatch(await book.innerText(), /狼队密议|队友|真实身份|行动结果|夜袭/);
        const note = book.locator("details").filter({hasText:"6 号报 3 号查杀"}).first();
        await note.locator("summary").click();
        assert.match(await note.innerText(), /我跳预言家，查杀3号/);
        assert(await book.evaluate(el => el.scrollWidth <= el.clientWidth));
        await book.getByRole("button", { name: "关闭" }).click();
        await click("记事");
    } else {
        await reach("#talk:enabled");
        await click("笔记");
        await page.getByLabel("查阅座位").selectOption("4");
        assert.match(await page.locator(".habit").innerText(), /记仇/);
        await click("记事");
        await seat(5);
        await click("问 5 号投谁");
        await reach(".followUp");
        await page.getByText("5 号报票 2 号", { exact: true }).waitFor();
        await draft.fill("别投２号，改投四号。");
        await fit();
        await click("继续追问");
        await reach(".followUp");
        assert.match(await page.locator(".announcement p").innerText(), /我改投4号/);
        await click("跟票");
        assert.match(await draft.inputValue(), /跟5号，今天投4号/);
        await draft.fill("");
        const recipient = page.getByLabel("追问对象");
        await recipient.selectOption("3");
        await click("请他评理");
        await page.context().setOffline(true);
        await page.reload();
        await draft.waitFor();
        assert.equal(await recipient.inputValue(), "3");
        assert.match(await draft.inputValue(), /你同意5号/);
        await click("继续追问");
        await reach("#talk:enabled");
        assert.match(await page.locator(".announcement p").innerText(), /5号.*4号/);
        assert.equal(await page.locator(".followUp").count(), 0);
        await draft.fill("过。");
        await click("结束发言");
        await reach(".turnRow");
        await seat(4);
    }
    const beforePlan = await savedGame();
    const preview = page.getByRole("dialog", { name: "试排票型" });
    assert.equal(await button("试排票型").count(), 1);
    await click("试排票型");
    await preview.waitFor();
    const firstGuess = preview.locator("select").first();
    const seatNo = (await firstGuess.getAttribute("aria-label")).split(" ")[0];
    const guessChoices = await firstGuess.locator("option").evaluateAll(items => items.map(o => o.value));
    assert(!guessChoices.includes(seatNo));
    assert(guessChoices.includes("1"));
    if (role === "村民") {
        assert.equal(await preview.getByLabel("5 号假设投向").inputValue(), "4");
        assert.equal(await preview.getByLabel("3 号假设投向").inputValue(), "0");
    }
    const rows = preview.locator("tbody tr");
    const initial = await rows.allTextContents();
    assert.equal(initial.length, await page.locator(".seat.legal").count());
    await firstGuess.selectOption("1");
    assert.notDeepEqual(await rows.allTextContents(), initial);
    assert(await preview.evaluate(d => d.scrollWidth <= d.clientWidth));
    await preview.getByRole("button", {name: "重置"}).click();
    assert.deepEqual(await rows.allTextContents(), initial);
    await page.keyboard.press("Escape");
    await preview.waitFor({state: "hidden"});
    assert.deepEqual(await savedGame(), beforePlan);
    if (role === "村民") {
        assert.equal(await page.locator(".seat.selected").count(), 1);
        await confirm();
    } else assert(await page.locator(".actionBtns .goldBtn").isDisabled());
    await click("票型");
    assert.equal(await log.locator(".voteTrial").count(), 0);
    await click("记事");
    await reach(".ending");
    await click("票型");
    if (role === "村民") {
        assert.equal(await log.locator(".whisper").count(), 0);
        assert.match(await page.locator(".pledgeProof").innerText(), /5 号报票 2 号.*改投 4 号/);
    }
    const trial = log.locator(".voteTrial").first();
    assert(await trial.count(), "expected a finished exile vote to replay");
    const original = await log.locator(".voters").allTextContents();
    await trial.locator("summary").click();
    const voter = trial.getByLabel("投票人");
    const target = trial.getByLabel("改投对象");
    if (role === "村民") assert.equal(await voter.inputValue(), "1");
    const puzzle = trial.getByRole("group", { name: "找出关键票" });
    await puzzle.getByRole("button", { name: "找出关键票" }).click();
    const answers = puzzle.locator("button");
    const answer = role === "村民" ? answers.first() : answers.last();
    await answer.click();
    assert.match(await puzzle.innerText(), /猜对了|再算一遍/);
    assert.match(await puzzle.innerText(), /种合法改法/);
    assert.equal(await target.inputValue(), "");
    await fit();
    await puzzle.getByRole("button", { name: "试这张票" }).click();
    assert(await target.inputValue());
    assert.match(await trial.locator("output").innerText(), /出局|加赛|翻牌/);
    await voter.selectOption(role === "村民" ? "1" : { index: 0 });
    await target.selectOption("");
    const options = await target.locator("option").evaluateAll(list => list.map(o => o.value));
    assert(!options.includes(await voter.inputValue()));
    assert(options.length >= 2);
    await target.selectOption(role === "村民" ? "3" : options[1]);
    assert.match(await trial.locator("output").innerText(), /出局|加赛|翻牌/);
    async function savedGame() {
        return page.evaluate(async () => {
            const db = await new Promise(resolve => {
                const req = indexedDB.open("moon-pages-" + location.pathname.replace(/index\.html$/, ""));
                req.onsuccess = () => resolve(req.result);
            });
            const read = db.transaction("tables").objectStore("tables").getAll();
            const records = await new Promise(resolve => { read.onsuccess = () => resolve(read.result); });
            db.close();
            return records;
        });
    }
    const saved = await savedGame();
    assert.equal(saved.length, 1);
    assert.equal(await trial.locator(".branchPaths").count(), 0);
    await trial.getByRole("button", { name: "推演到终局" }).click();
    const paths = trial.locator(".branchPaths button");
    await paths.last().waitFor();
    assert.equal(await paths.count(), 2);
    if (role === "村民") {
        assert.match(await paths.first().innerText(), /第 3 夜/);
        const divergence = await trial.locator(".firstChange p").allTextContents();
        assert.equal(divergence.length, 2);
        assert.notEqual(divergence[0].slice(5), divergence[1].slice(5));
    }
    for (const path of await paths.all()) {
        assert.match(await path.innerText(), /狼队胜|好人胜/);
        await path.click();
        assert.equal(await path.getAttribute("aria-pressed"), "true");
        await trial.locator(".branchLog summary").click();
        assert(await trial.locator(".branchLog li").count());
        assert.doesNotMatch(await trial.locator(".branchLog").innerText(), /狼队决定夜袭|查验结果 ·/);
        await fit();
    }
    await paths.first().click();
    const take = trial.getByRole("button", { name: "接手推演" });
    assert(await take.count(), "推演出现后续行动时可以接手");
    await take.click();
    const night = page.getByRole("dialog", { name: "接手推演" });
    await night.waitFor();
    // A night ending keeps the dark game palette underneath a light paper dialog.
    assert.equal(await night.locator(".nightReplay").evaluate(el => getComputedStyle(el).color), "rgb(67, 85, 75)");
    const seatChoice = night.getByLabel("行动时机");
    assert.match(await seatChoice.locator("option").first().textContent(), /第 \d+ 夜.*号.*(狼人|白狼王|女巫|守卫|预言家)/);
    const action = night.getByLabel("改用行动");
    const run = night.getByRole("button", { name: "演到终局" });
    assert(await run.isDisabled());
    const challenge = night.getByRole("button", { name: "替败方翻盘" });
    assert.equal(await challenge.count(), 1, "终局能以落败方视角猜下一手");
    await challenge.click();
    const replyPuzzle = night.getByRole("region", { name: "换边挑战" });
    await replyPuzzle.waitFor();
    assert.equal(await night.locator(".replayVariants").count(), 0);
    assert.equal(await replyPuzzle.locator("output").count(), 0);
    const tally = replyPuzzle.getByLabel("本路线挑战进度");
    assert.match(await tally.innerText({timeout:2000}), /已答 0 .*猜对 0/);
    const firstQuestion = await replyPuzzle.locator("h3").innerText();
    await replyPuzzle.getByText("看一条线索").click();
    assert.match(await replyPuzzle.locator("details").innerText(), /合票夜袭/);
    assert.doesNotMatch(await replyPuzzle.locator("details").innerText(), /查验结果|狼队密议|猜对|没猜中/);
    await replyPuzzle.getByRole("button", {name:"换一席"}).click();
    assert.notEqual(await replyPuzzle.locator("h3").innerText(), firstQuestion);
    assert.equal(await replyPuzzle.locator("details[open]").count(), 0);
    await replyPuzzle.getByRole("button", {name:"都不能翻盘"}).click();
    await replyPuzzle.locator("output").waitFor();
    const flips = replyPuzzle.locator("[data-flip=true]");
    const count = await flips.count();
    assert.match(await replyPuzzle.locator("output").innerText(), count ? /没猜中/ : /猜对/);
    assert(await night.evaluate(el => el.scrollWidth <= el.clientWidth));
    await replyPuzzle.getByRole("button", {name:"回到推演"}).click();
    assert.equal(await seatChoice.inputValue(), "0");
    await page.waitForFunction(() => document.activeElement?.textContent === "替败方翻盘", null, { timeout: 3000 });
    await challenge.click();
    assert.match(await tally.innerText(), /已答 1 /);
    assert.equal(await replyPuzzle.locator("h3").innerText(), firstQuestion);
    await replyPuzzle.locator("button[data-move]").first().click();
    await replyPuzzle.locator("output").waitFor();
    const picked = replyPuzzle.locator("[aria-pressed=true]");
    assert.match(await replyPuzzle.locator("output").innerText(), await picked.getAttribute("data-flip") === "true" ? /猜对/ : /没猜中/);
    const savedScore = await tally.innerText();
    assert.match(savedScore, /已答 2 /);
    await replyPuzzle.getByRole("button", {name:"换一席"}).click();
    assert.equal(await tally.innerText(), savedScore);
    assert.equal(await replyPuzzle.getByRole("button", {name:"都不能翻盘"}).getAttribute("aria-pressed"), "true");
    await replyPuzzle.getByRole("button", {name:"回到推演"}).click();
    await challenge.click();
    assert.equal(await tally.innerText(), savedScore);
    const trialMove = replyPuzzle.locator("[data-move]").first();
    const expectedWinner = (await trialMove.innerText()).match(/狼队胜|好人胜/)[0];
    await trialMove.click();
    await night.locator(".nightSteps li").waitFor();
    assert((await night.locator(".nightOutcome span").last().innerText()).includes(expectedWinner));
    await night.getByRole("button", { name: "撤回上一步" }).click();
    assert.equal(await night.locator(".nightSteps li").count(), 0);
    await challenge.click();
    assert.equal(await tally.innerText(), savedScore, "撤回后恢复原路线进度");
    await replyPuzzle.getByRole("button", {name:"回到推演"}).click();
    await seatChoice.selectOption({ index: 0 });
    const compare = night.getByRole("button", { name: "比较这一手" });
    assert.equal(await compare.count(), 1, "同一席能一次比较所有合法替代行动");
    const variants = night.getByRole("region", { name: "这一步的其他走法" });
    await compare.click();
    await variants.waitFor();
    const alternatives = variants.getByRole("button");
    assert.equal(await alternatives.count(), (await action.locator("option").count()) - 1);
    assert.match(await variants.innerText(), /种走法.*种改变胜方/);
    assert.doesNotMatch(await variants.innerText(), /胜率|概率|查验结果|密议/);
    assert(await night.evaluate(el => el.scrollWidth <= el.clientWidth));
    const firstVariant = await alternatives.first().innerText();
    assert.match(firstVariant, /第 \d+ [天夜]/);
    const selected = role === "村民" ? alternatives.filter({ hasText: "提议夜袭 6 号" }) : alternatives.first();
    const forecast = (await selected.innerText()).match(/狼队胜|好人胜/)[0];
    if (role === "村民") {
        assert.equal(forecast, "好人胜");
        assert.match(await variants.innerText(), /4 种走法，其中 1 种改变胜方/);
    }
    await selected.click();
    await night.locator(".nightSteps li").waitFor();
    assert((await night.locator(".nightOutcome span").last().innerText()).includes(forecast));
    if (role === "村民") assert.match(await night.getByRole("status").innerText(), /胜负逆转/);
    assert.equal(await variants.count(), 0);
    await night.getByRole("button", { name: "撤回上一步" }).click();
    assert.equal(await alternatives.first().innerText(), firstVariant);
    await seatChoice.selectOption({ index: 1 });
    assert.equal(await variants.count(), 0);
    await seatChoice.selectOption({ index: 0 });
    await night.getByRole("button", { name: "收起对照" }).click();
    assert.equal(await variants.count(), 0);
    await action.selectOption({ index: 1 });
    await run.click();
    await night.locator(".nightSteps li").waitFor();
    assert.match(await night.getByRole("status").innerText(), /胜负逆转|胜方不变/);
    assert(await night.evaluate(el => el.scrollWidth <= el.clientWidth));
    await night.locator(".branchLog summary").click();
    assert(await night.locator(".branchLog li").count());
    assert.doesNotMatch(await night.locator(".branchLog").innerText(), /狼队决定夜袭|查验结果 ·/);
    const undo = night.getByRole("button", { name: "撤回上一步" });
    if (role === "狼人") {
        const first = await night.getByRole("status").innerText();
        const remaining = await seatChoice.locator("option").allTextContents();
        assert.match(remaining[0], /第 2 天放逐/);
        const nextNight = remaining.findIndex(text => text.includes("第 3 夜"));
        assert(nextNight > 0);
        await seatChoice.selectOption({ index: nextNight });
        await action.selectOption({ index: 1 });
        await run.click();
        await night.locator(".nightSteps li").nth(1).waitFor();
        await undo.click();
        assert.equal(await night.getByRole("status").innerText(), first);
        await seatChoice.selectOption({ index: remaining.findIndex(text => text.includes("第 2 天放逐")) });
        assert.match(await action.locator("option").nth(1).textContent(), /投给/);
        await compare.click();
        await variants.waitFor();
        assert.match(await alternatives.first().innerText(), /投给/);
        await alternatives.first().click();
        const step = night.locator(".nightSteps li").nth(1);
        await step.waitFor();
        assert.match(await step.innerText(), /放逐/);
        assert.match(await step.innerText(), /本步/);
        assert(await night.evaluate(el => el.scrollWidth <= el.clientWidth));
        await undo.click();
        assert.equal(await night.getByRole("status").innerText(), first);
    }
    await undo.click();
    assert.equal(await night.locator(".nightSteps li").count(), 0);
    await page.keyboard.press("Escape");
    await night.waitFor({ state: "hidden" });
    await trial.locator(".nightOpen:focus").waitFor({ timeout: 3000 });
    assert.deepEqual(await savedGame(), saved);
    await target.selectOption("");
    assert.equal(await paths.count(), 0);
    assert.deepEqual(await log.locator(".voters").allTextContents(), original);
    await fit();
    await click("记事");
    await click("票型");
    assert.equal(await log.locator(".voteTrial").first().getByLabel("改投对象").inputValue(), "");
    assert.deepEqual(errors, []);
    console.log("PASS", role, width, await page.locator(".announcer").innerText());
    await page.close();
}
try {
    await play(0, "村民", 320);
    await play(6, "狼人", 390);
    await play(1, "村民", 1366);
} finally {
    await browser.close();
}
