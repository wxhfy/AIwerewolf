import assert from "node:assert/strict";
import { chromium } from "playwright";

const url = process.env.WEB || "http://127.0.0.1:18789/AIwerewolf/";
const browser = await chromium.launch();
try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "no-preference" });
    await page.goto(url);
    await page.getByRole("link", { name: "七人选段" }).click();
    const press = (name) => page.getByRole("button", { name, exact: true }).click();
    async function chapter(phase) {
        const scene = page.locator(`.sceneChange[data-phase="${phase}"][open]`);
        await scene.waitFor({ timeout: 8000 });
        const motion = await scene.locator(".sceneSky").evaluate((el) => getComputedStyle(el).animationName);
        await press("跳过动画");
        return motion;
    }
    const palette = () => page.locator(".atTable").evaluate((el) => {
        const style = getComputedStyle(el);
        return [style.backgroundColor, style.color];
    });
    const night = await chapter("night");
    await press("暂停");
    const dark = await palette();
    const spoiler = page.getByText(/毒杀最后一狼/);
    assert.equal(await spoiler.count(), 0);
    await page.locator(".chapters").getByText("警徽竞选", { exact: true }).click();
    const day = await chapter("day");
    const light = await palette();
    assert.notEqual(night, day, "日出与入夜需要不同的镜头运动");
    assert.notEqual(dark[0], light[0], "整张牌桌应跟随昼夜换底色");
    assert.notEqual(dark[1], light[1], "夜间需要浅色文字");
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.locator(".chapters").getByText("第三夜用药", { exact: true }).click();
    await page.locator(".byNight").waitFor();
    assert.deepEqual(await palette(), dark);
    assert.equal(await spoiler.count(), 1);
    assert.equal(await page.locator(".sceneChange[open]").count(), 0);
    await press("终局");
    assert.deepEqual(await palette(), light);
    for (const width of [320, 390, 1024, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        const scores = page.locator(".excerptScore");
        assert.equal(await scores.count(), 7);
        assert(await scores.evaluateAll((nodes) => nodes.every((node) => {
            const seat = node.closest(".seat").getBoundingClientRect();
            const rect = node.getBoundingClientRect();
            return rect.left >= seat.left - 1 && rect.right <= seat.right + 1 && node.scrollWidth <= node.clientWidth;
        })), "终局分数需要在座位宽度内完整显示 " + width);
    }
    await page.getByRole("link", { name: "回村" }).click();
    await press("入座");
    await press("预言家");
    await press("确认入座");
    await press("开始");
    await page.locator(".seat.legal").first().waitFor();
    assert.deepEqual(await palette(), dark);
    const tops = await page.locator(".seat .avatar").evaluateAll((nodes) => nodes.map((n) => n.getBoundingClientRect().top));
    assert.equal(tops.length, 9);
    assert(Math.max(...tops) - Math.min(...tops) < 10, "桌面人物保持横排");
    console.log("PASS 昼夜镜头、整桌配色、跳过动画、减少动态效果、九人横排");
} finally {
    await browser.close();
}
