// Paired first-day replays. Only the human speech changes, including through a runoff.
import assert from "node:assert/strict";
import { compareReports } from "./reports.mjs";
import { publicStance } from "./bot.js";
import { playTurn } from "./game.js";

function firstDay(seed, speech, version = 5) {
    const game = { seed, count: 9, mode: "play", role: "Villager", bot_version: version, moves: [] };
    let spoke = false;
    for (let step = 0; step < 24; step++) {
        const { events, prompt, winner } = playTurn(game);
        if (winner || prompt.kind === "CONTINUE") {
            const votes = events.filter(e => e.kind === "vote" && e.text === "放逐");
            const pledge = events.find(e => e.pledge);
            return {
                pledge,
                voted: votes.find(e => e.actor === 3)?.target,
                mine: votes.find(e => e.actor === 1)?.target,
                others: votes.filter(e => e.actor !== 1).map(e => e.target),
                exile: events.find(e => e.kind === "death" && e.text.startsWith("被放逐"))?.target,
            };
        }
        const option = prompt.options[0];
        const move = { option: option.id };
        if (option.type === "talk") {
            const first = !spoke && prompt.phase === "DAY_SPEECH";
            move.speech = first ? speech : "过。";
            if (first) spoke = true;
        }
        game.moves.push(move);
    }
    assert.fail("首日未结束，种子 " + seed);
}

const sample = { games: 100, replies: 0, switches: 0, differentVotes: 0, differentExiles: 0 };
for (let seed = 0; seed < sample.games; seed++) {
    const ask = firstDay(seed, "3号，你今天打算投谁？");
    assert.equal(ask.pledge?.actor, 3, "3 号需要亲自回答，种子 " + seed);
    sample.replies++;
    if (ask.voted !== ask.pledge.pledge) sample.switches++;
    const accuse = firstDay(seed, "我怀疑3号。");
    const defend = firstDay(seed, "我保3号。");
    assert.equal(accuse.mine, defend.mine);
    if (accuse.others.some((target, i) => target !== defend.others[i])) sample.differentVotes++;
    if (accuse.exile !== defend.exile) sample.differentExiles++;
}
assert(sample.switches > 0 && sample.switches < sample.replies, "应有守约和改票两种情况");
assert(sample.differentVotes && sample.differentExiles, "公开发言应能改变他人的选票和当天的结果");
console.log("PASS 九人村民局首日对照", sample);

const report = "我是预言家，第1夜我验了2号，是查杀。";
assert.equal(publicStance(report, 7), null);
for (const line of [report, "我是预言家，验了2号是狼，先听解释。", "我跳预言家，昨夜验二号是狼。", "我是预言家，２号查杀。", "我是预言家，第一夜我查验了 2 号，结果是狼人。"])
    assert.equal(publicStance(line, 8), 2);
assert.equal(publicStance(report + "我投3号。", 8), 3);
for (const line of ["我是预言家，2号金水。", "如果我是预言家，2号查杀。", "3号说我是预言家，2号查杀。", "我是预言家，2号查杀吗？",
    "我是预言家，昨夜我没验2号是狼。", "我是预言家，2号是狼。", "我是预言家，验了2号不是狼。", "我是预言家，验2号是狼。我说错了。",
    "我是预言家，验2号是狼，撤回。", "我是预言家，验2号是狼，还是好人？"])
    assert.equal(publicStance(line, 8), null);

for (const line of ["我是预言家。查杀2号吗？", "我是预言家，2号查杀。不对。", "我是预言家，查杀2号吗？", "我是预言家，查杀2号。撤回。", "3号说我是预言家，查杀2号。",
    "他说「我是预言家，查杀2号」。", "假如我是预言家，查杀2号。"]) assert.equal(publicStance(line, 8), null);
assert.equal(publicStance("我是预言家，查杀2号。撤回。我投3号。", 8), 3);
assert.equal(publicStance("我是预言家，验到2号是狼。你们敢跟吗？", 8), 2);
for (let seed = 0; seed < 12; seed++) {
    const play = line => firstDay(seed, line, 8);
    assert.deepEqual(play(report), play("我是预言家，查杀2号。"));
    assert.deepEqual(play("我是预言家，2号金水。"), play("我是预言家，验了2号，是好人。"));
    assert.deepEqual(play("3号说我是预言家，查杀2号。"), play("过。"));
}

// A white wolf can end the day during speeches. Count the interruption,
// never fill the absence of a ballot with a vote against the reported seat.
const explosion = compareReports(10, 61006, 1);
assert.equal(explosion.neutral.interrupted, 0);
assert.equal(explosion.full.interrupted, 1);
assert.equal(explosion.full.ballots, 0);
for (const count of [8, 9, 10, 12]) {
    const result = compareReports(count, 61000, 12);
    assert(result.eligible > 0);
    assert.equal(result.sameContinuation, result.eligible);
    assert.deepEqual(result.short, result.full);
}
