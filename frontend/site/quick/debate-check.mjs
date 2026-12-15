// Paired first-day replays. Only the human speech changes, including through a runoff.
import assert from "node:assert/strict";
import { playTurn } from "./game.js";

function firstDay(seed, speech) {
    const game = { seed, count: 9, mode: "play", role: "Villager", bot_version: 4, moves: [] };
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
