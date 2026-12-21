import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

const module = await build({
    entryPoints: [fileURLToPath(new URL("../../components/table/votePlan.ts", import.meta.url))],
    bundle: true, write: false, format: "esm",
});
const { votePlan } = await import("data:text/javascript;base64," + Buffer.from(module.outputFiles[0].contents).toString("base64"));

const actors = [1, 2, 3, 4, 5, 6];
const timeline = [
    { kind: "badge", target: 6 },
    { kind: "death", target: 6 },
    { kind: "badge", target: 1 },
    { kind: "reveal", target: 4 },
    { kind: "speech", day: 1, actor: 2, text: "我投3号。", pledge: 3 },
    { kind: "speech", day: 2, actor: 2, text: "我怀疑3号。", retort: 3 },
    { kind: "speech", day: 2, actor: 3, text: "我投1号。", pledge: 1 },
    { kind: "speech", day: 2, actor: 3, text: "我改投5号。", retort: 5 },
    { kind: "speech", day: 2, actor: 5, text: "我投2号。", pledge: 2, private: true },
    { kind: "vote", day: 2, actor: 2, target: 1, weight: 1, private: true },
    { kind: "news", day: 1, phase: "DAY_PK_SPEECH" },
];
const initial = votePlan(actors, 1, [2, 3, 4, 5], timeline, 2);
assert.deepEqual(initial.others, [2, 3, 5]);
assert.deepEqual(initial.optionsFor(2), [1, 3, 4, 5]);
assert.deepEqual(initial.pledges, { 3: 5 });
assert.equal(initial.weight(1), 1.5);
const draft = initial.calculate(initial.pledges);
assert.equal(draft.unknown, 2);
assert.deepEqual(draft.rows.map(r => r.votes), [1.5, 1.5, 1.5, 2.5]);
assert.match(draft.rows[0].result, /暂/);
assert.doesNotMatch(draft.rows[0].result, /加赛|出局/);
assert.equal(draft.remaining, 2);
assert.match(draft.rows[3].result, /5 号无法被追平/);
const four = votePlan([1, 2, 3, 4], 1, [2, 3, 4], [], 2);
// 同为 2 比 1，余下的 4 号不能投自己，但能投 1 号。
assert.match(four.calculate({ 2: 4, 3: 2 }).rows[0].result, /2 号无法被追平/);
assert.match(four.calculate({ 2: 1, 3: 2 }).rows[0].result, /2 号暂领先/);
const noSheriff = [...timeline, { kind: "badge", target: null }];
const opening = votePlan(actors, 1, [2, 3, 4, 5], noSheriff, 2);
const complete = opening.calculate({ 2: 4, 3: 5, 5: 4 });
assert.equal(complete.unknown, 0);
assert.match(complete.rows[3].result, /4、5 号进入加赛/);
assert.match(complete.rows[2].result, /4 号最高/);
const tieNews = { day: 2, kind: "news", phase: "DAY_PK_SPEECH" };
const runoff = votePlan(actors, 1, [4, 5], [...noSheriff, tieNews], 2);
assert.deepEqual(runoff.others, [2, 3]);
assert.deepEqual(runoff.pledges, {});
assert.deepEqual(runoff.optionsFor(3), [4, 5]);
assert.equal(runoff.calculate({ 2: 1, 3: 5, 4: 5, 6: 5 }).unknown, 1);
const tie = votePlan([1, 2, 3, 4], 1, [3, 4], [tieNews], 2).calculate({ 2: 3 });
assert.match(tie.rows[1].result, /再次平票，无人出局/);
assert.equal(tie.rows[0].votes, 2);
console.log("PASS 公开报票、撤换警徽、翻牌、待定票、加赛与再平票");
