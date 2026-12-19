// 对已有的本地服务跑真实 UI 和 API。无需 worker、外部模型或测试数据。
import assert from "node:assert/strict";
import { chromium } from "playwright";

const baseURL = process.env.WEB || "http://127.0.0.1:3001";
const browser = await chromium.launch();

async function play(width, height, role) {
    const page = await browser.newPage({
        baseURL,
        viewport: { width, height },
        reducedMotion: width < 500 ? "reduce" : "no-preference",
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("response", (r) => {
        if (r.status() >= 400 && r.url().includes("/api/")) errors.push(r.status());
    });
    page.setDefaultTimeout(Number(process.env.WEB_TIMEOUT_MS) || 10000);
    const button = (name) => page.getByRole("button", { name, exact: true });
    const press = (name) => button(name).click();
    const assertFit = async () =>
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "页面溢出");
    try {
        await page.goto(baseURL, { waitUntil: "networkidle" });
        await assertFit();
        await press("村口推理");
        await press("一票翻案");
        const puzzle = page.locator(".ballotCase");
        const note = puzzle.getByRole("status");
        await press("一票改不了");
        assert.match(await note.innerText(), /再想想/);
        await press("9 号改投 6 号");
        assert.match(await note.innerText(), /6 号出局/);
        await press("辨认狼人");
        await button("验明身份").waitFor();
        await press("一票翻案");
        for (const [move, verdict] of [
            ["7 号改投 9 号", "加赛"],
            ["3 号改投 7 号", "7 号出局"],
            ["一票改不了", "仍是最高票"],
        ]) {
            await press("下一题");
            await press(move);
            assert((await note.innerText()).includes(verdict));
            assert(await puzzle.evaluate((el) => el.scrollWidth <= el.clientWidth));
        }
        await press("回村");
        await page.getByRole("dialog").waitFor({ state: "hidden" });
        await assertFit();
        if (role) {
            await press("入座");
            await press(role);
            await press("确认入座");
            await press("开始");
            await page.locator(".seat.legal").first().waitFor();
            assert.equal(await page.locator(".seat small:empty").count(), 8);
            await page.reload({ waitUntil: "networkidle" });
            assert.equal(await page.locator(".identity").count(), 0);
            await press("笔记");
            await page.getByLabel("查阅座位").selectOption("3");
            await press("疑狼");
            assert.equal(await page.locator(".seat").nth(2).locator("small").innerText(), "疑狼");
            await page.reload({ waitUntil: "networkidle" });
            assert.equal(await page.locator(".seat").nth(2).locator("small").innerText(), "疑狼");
            const checked = page.locator(".seat.legal").first();
            const checkedSeat = String(Number(await checked.locator(".avatar b").innerText()));
            await checked.click();
            await page.locator(".actionBtns .goldBtn").click();
            await page.locator(".line.check.personal").waitFor();
            await press("笔记");
            await page.getByLabel("查阅座位").selectOption(checkedSeat);
            assert.equal(await button("疑狼").count(), 0, "查验结果明确后不再提示猜测阵营");
            await press("记事");
        } else {
            await page.getByRole("button", { name: /12 人/ }).click();
            await press("旁观");
            await press("暂停");
            await press("切换播放速度");
            await press("下一条");
            assert.equal(await page.locator(".seat small:empty").count(), 0);
        }
        const faces = page.locator(".seat img.face");
        assert.equal(await faces.count(), role ? 9 : 12);
        const portraits = await faces.evaluateAll(async (images) => {
            await Promise.all(images.map((img) => img.decode()));
            return images.map((img) => img.currentSrc);
        });
        assert.equal(new Set(portraits).size, portraits.length, "每席应使用不同的本地小像");
        // Keep speech acknowledgement slower than a render. The previous input is
        // still mounted but disabled until the confirmed snapshot arrives.
        if (role) {
            await page.route("**/api/v1/tables/*/moves", async (route) => {
                if (route.request().postData()?.includes('"talk"')) await page.waitForTimeout(250);
                await route.continue();
            });
        }
        for (let i = 0; i < 130; i++) {
            const panel = page.locator(".commandPanel");
            await page.waitForFunction(() =>
                document.querySelector(
                    ".issue, .seat.legal:enabled, .controls .skip:enabled, .talkForm input:enabled, .actionBtns :enabled, .hearingPass:enabled, .chapters",
                ),
            );
            assert.equal(await page.locator(".issue").count(), 0);
            await assertFit();
            if (await button("回看本局").count()) break;
            assert.equal(await page.locator(".chapters").count(), 0, "结算前不展示未来的章节");
            const skip = panel.locator(".skip:enabled");
            if (await skip.count()) {
                await skip.click();
            } else if (await panel.locator("#talk:enabled").count()) {
                await page.locator(".sceneChange[open]").waitFor({ state: "hidden" });
                await panel.locator("#talk:enabled").fill("我怀疑 3 号，想听听他的判断。");
                await panel.locator(".talkForm button").click();
            } else if (await panel.locator(".hearingPass:enabled").count()) {
                await press("不接话，直接投票");
            } else if (await page.locator(".seat.legal").count()) {
                await page.locator(".seat.legal").first().click();
                await panel.locator(".goldBtn:enabled").first().click();
            } else {
                await panel.locator(".actionBtns button:enabled").last().click();
            }
        }
        await button("回看本局").waitFor();
        // 从这盘的公开发言取一条真实的点名记录，不能把 12 号算作 2 号。
        await press("记事");
        const clue = await page.locator(".line.speech").evaluateAll((rows) => {
            for (const row of rows) {
                const text = row.querySelector("p").textContent;
                const speaker = parseInt(row.querySelector("b").textContent);
                const target = parseInt(text.match(/\d+\s*号/)?.[0]);
                if (target && speaker !== target) return { target, text };
            }
        });
        assert(clue, "应有点名发言");
        await press("笔记");
        await page.getByLabel("查阅座位").selectOption(String(clue.target));
        const mention = page.locator(".line.speech").filter({ hasText: clue.text }).first();
        assert(await mention.count(), "该席的笔记应收录其他人提到自己的发言");
        assert.equal(parseInt(await mention.locator("mark").first().textContent()), clue.target);
        await mention.getByRole("button", { name: "回到此处" }).click();
        assert.equal(await page.locator(".announcement p").textContent(), clue.text);
        assert(await button("播放").count(), "回看线索后应停在证据发生时");
        await press("终局");
        await page.getByLabel("查阅座位").selectOption("1");
        assert.equal(await button("疑狼").count(), 0);
        await press("票型");
        const weighted = page.locator(".ballots").filter({ hasText: "警长）" });
        const round = (await weighted.count()) ? weighted.first() : page.locator(".ballots").first();
        await round.waitFor();
        const tallies = await round
            .locator(".voters")
            .evaluateAll((groups) =>
                groups.map((group) => [
                    parseInt(group.parentElement.querySelector("strong").textContent),
                    [...group.children].reduce(
                        (sum, voter) => sum + (voter.textContent.includes("警长") ? 1.5 : 1),
                        0,
                    ),
                ]),
            );
        await round.getByRole("button", { name: "回看计票" }).click();
        assert.deepEqual(
            await page
                .locator(".seat .seatVotes")
                .evaluateAll((chips) =>
                    chips.map((chip) => [
                        parseInt(chip.parentElement.querySelector("b").textContent),
                        parseFloat(chip.textContent),
                    ]),
                ),
            tallies.sort(([a], [b]) => a - b),
        );
        if (width < 500)
            assert.equal(await page.locator(".flight").isVisible(), false, "手机网格不应显示圆桌飞票");
        await press("终局");
        // Both transports must finish a paired trial, with no interaction
        // needed from the original human or from a model seat.
        const trial = page.locator(".voteTrial").first();
        await trial.locator("summary").click();
        await trial.getByLabel("改投对象").selectOption({ index: 1 });
        await trial.getByRole("button", { name: "推演到终局" }).click();
        const pair = trial.locator(".branchPaths button");
        await pair.last().waitFor();
        assert.equal(await pair.count(), 2);
        assert.match(await trial.innerText(), /最早的不同|公开经过相同/);
        await assertFit();
        // The modal night scene blocks clicks until shortly before the first check.
        // Test the first visible frame without racing the autoplay timer.
        await page.emulateMedia({ reducedMotion: "reduce" });
        await press("回看本局");
        await press("暂停");
        assert.match(await page.locator(".announcement").innerText(), /天黑请闭眼/);
        if (role) assert.equal(await page.locator(".seat small:empty").count(), 8);
        assert.equal(await page.locator(".seatVotes").count(), 0);
        assert.equal(await page.locator(".ballots").count(), 0);
        await press("下一节");
        assert.match(await page.locator(".phaseChip").innerText(), /第 1 天/);
        await press("终局");
        await page.getByRole("link", { name: "回村" }).click();
        await press("对局簿");
        await page.locator(".records a").first().click();
        await button("回看本局").waitFor();
        if (width < 500) {
            // The seal can appear on the last seat of any row. Check the widest animation frame.
            await page.emulateMedia({ reducedMotion: "no-preference" });
            await page.locator(".seat .avatar").last().evaluate((avatar) => {
                avatar.parentElement.classList.add("gone");
                const seal = document.createElement("span");
                seal.className = "deadTag";
                seal.textContent = "出局";
                seal.style.animationPlayState = "paused";
                avatar.replaceChildren(seal);
            });
            await assertFit();
        }
        assert.deepEqual(errors, []);
        console.log("PASS", width, role || "旁观");
    } finally {
        await page.close();
    }
}
try {
    await play(1440, 900, "预言家");
    await play(390, 844);
} finally {
    await browser.close();
}
