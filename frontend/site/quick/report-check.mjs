import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

const bundle = await build({
    entryPoints: [fileURLToPath(new URL("../../components/table/publicReports.ts", import.meta.url))],
    bundle: true, write: false, format: "esm",
});
const { publicReports } = await import("data:text/javascript;base64," + Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const speech = (seq, actor, text, more = {}) => ({
    seq, actor, text, day: 1, phase: "DAY_SPEECH", kind: "speech", private: false, ...more,
});
const red = "我是预言家，5号查杀。";
const hidden = [
    speech(1, 1, red, { private: true }),
    speech(2, 1, red, { phase: "NIGHT_WOLF_ACTION" }),
    speech(3, 1, red, { kind: "check" }),
    speech(4, 1, red, { private: undefined }),
];
for (const [index, text] of [
    "如果我是预言家，5号查杀", "他说我是预言家，5号查杀。", "我是预言家，5号查杀吗？",
    "我是预言家，5号查杀，才怪。", "我是预言家，5号查杀。口误。", "我是预言家，5号查杀。我收回。",
    "我是预言家，5号是狼。", "我是预言家，3号金水。", "我是预言家，10号金水。",
    "我是预言家，3号查杀。5号也查杀。", "我是预言家，5号查杀。这是他说的。",
].entries()) hidden.push(speech(index + 5, 3, text));
assert.deepEqual(publicReports(hidden, 9), []);
const rows = [
    ...hidden,
    speech(20, 3, "我跳预言家，查杀５号！"),
    speech(21, 4, "我是预言家，第一夜我验了五号，是好人。"),
    speech(22, 3, red),
    speech(23, 3, "我是预言家，7号金水。"),
    speech(24, 3, "我是预言家，5号金水。", {day: 2}),
];
const first = publicReports(rows.slice(0, -4), 9);
assert.equal(first.length, 1);
assert.deepEqual(first[0].notes, []);
const records = publicReports(rows, 9);
assert.deepEqual(records.map(r => [r.actor, r.target, r.claim]), [[3,5,"查杀"],[4,5,"金水"],[3,5,"查杀"],[3,7,"金水"],[3,5,"金水"]]);
assert.equal(records[0].text, rows.at(-5).text);
assert.match(records[1].notes.join(""), /3 号/);
assert.doesNotMatch(records[2].notes.join(""), /夜数/);
assert.match(records[3].notes.join(""), /夜数/);
assert.match(records[4].notes.join(""), /改口/);
assert.deepEqual(publicReports(rows.slice(0, -4), 9), first);
console.log("PASS 报验簿仅按已播公开发言，座号、转述、重复、矛盾、时间回退与身份隔离");

const { playTurn } = await import("./game.js");
const game = {
    seed: 0, mode: "play", count: 9, role: "Villager", bot_version: 10,
    moves: [{option:"stay"}, {option:"vote:5"}],
};
const reports = publicReports(playTurn(game).events, 9);
assert.ok(reports.some(r => r.actor === 6 && r.target === 3 && r.claim === "金水"));
assert.ok(reports.some(r => r.actor === 7 && r.target === 5 && r.claim === "查杀"));
for (const [actor, speech, admission] of [
    [6, "要是3号翻了狼，你怎么解释这张金水？", /3号的金水是我发的/],
    [7, "要是5号翻了好人，你怎么解释这张查杀？", /5号的查杀是我报的/],
]) {
    const answer = bot_version => playTurn({ ...game, bot_version, moves: [...game.moves, {option:"press:"+actor, speech}] }).events.at(-1);
    assert.match(answer(10).text, admission);
    assert.doesNotMatch(answer(9).text, admission);
    assert.equal(answer(10).pledge, answer(9).pledge);
}
