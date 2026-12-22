// Offline paired replays. Play a seer from the human projection, then audit the
// other villagers' first-round ballots only after the game has ended.
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import { playTurn } from "./game.js";

function play(count, seed, version, arm) {
    const game = { seed, count, mode: "play", role: "Seer", bot_version: version, moves: [] };
    let table, point;
    while (!(table = playTurn(game)).winner) {
        assert(table.players.slice(1).every(p => !p.role));
        const { options, kind, phase } = table.prompt;
        const checks = table.events.filter(e => e.kind === "check");
        const alive = seat => !table.events.some(e => e.kind === "death" && e.target === seat);
        const red = checks.find(c => alive(c.target) && c.text === "狼人");
        const unknown = options.filter(o => !checks.some(c => c.target === o.target));
        const pool = unknown.length ? unknown : options;
        const pick = pool[(seed * 13 + game.moves.length * 19) % pool.length];
        let choice = options[0], speech;
        if (kind === "DIVINE") choice = pick;
        else if (kind === "VOTE") choice = options.find(o => o.target === red?.target) ?? pick;
        else if (kind === "HEARING") choice = options.at(-1);
        else if (choice.type === "talk") {
            speech = "我想再听听别人的理由。";
            if (phase === "DAY_SPEECH" && red && !point) {
                point = { index: table.events.length, seat: red.target, night: red.day };
                if (arm === "short") speech = `我是预言家，查杀${red.target}号。`;
                if (arm === "full") speech = `我是预言家，第${red.day}夜我验了${red.target}号，是查杀。`;
            }
        }
        game.moves.push({ option: choice.id, ...(speech && { speech }) });
        assert(game.moves.length < 128);
    }
    assert.notEqual(table.events.at(-1).text, "max_days_reached");
    if (!point) return null;
    const statement = table.events[point.index];
    assert.equal(statement.actor, 1);
    assert.equal(statement.phase, "DAY_SPEECH");
    const later = table.events.slice(point.index + 1);
    const today = later.filter(e => e.day === statement.day);
    const good = seat => !["Werewolf", "WhiteWolfKing"].includes(table.players[seat - 1].role);
    const round = today.filter(e => e.kind === "vote" && e.text === "放逐");
    const interrupted = today.some(e => e.kind === "skill" && e.text === "自爆带走");
    assert(round.length || interrupted, `Missing ballots at ${count}/${seed}/${arm}`);
    const votes = round.filter(e => e.actor !== 1 && good(e.actor)).map(e => [e.actor, e.target]);
    const exiled = today.some(e => e.kind === "death" && e.text.startsWith("被放逐") && e.target === point.seat);
    return { point, statement, later, votes, exiled, interrupted: !round.length, won: table.winner === "village" };
}

export function compareReports(count, start, games, version = 10) {
    assert([8, 9, 10, 12].includes(count) && [7, 8, 9, 10].includes(version));
    assert(Number.isSafeInteger(start) && Number.isSafeInteger(games) && start >= 0 && games > 0 && start + games <= 2 ** 32);
    const totals = () => ({ interrupted: 0, ballots: 0, matching: 0, exiles: 0, wins: 0 });
    const result = { count, start, games, version, eligible: 0, sameVotes: 0, sameWinner: 0, sameContinuation: 0,
        neutral: totals(), short: totals(), full: totals() };
    for (let seed = start; seed < start + games; seed++) {
        const neutral = play(count, seed, version, "neutral");
        if (!neutral) continue;
        const short = play(count, seed, version, "short");
        const full = play(count, seed, version, "full");
        result.eligible++;
        assert.notEqual(short.statement.text, full.statement.text);
        for (const [name, arm] of Object.entries({ neutral, short, full })) {
            assert.deepEqual(arm.point, neutral.point);
            const row = result[name];
            row.interrupted += arm.interrupted;
            row.ballots += arm.votes.length;
            row.matching += arm.votes.filter(([, seat]) => seat === arm.point.seat).length;
            row.exiles += arm.exiled;
            row.wins += arm.won;
        }
        result.sameVotes += short.interrupted === full.interrupted && JSON.stringify(short.votes) === JSON.stringify(full.votes);
        result.sameWinner += short.won === full.won;
        result.sameContinuation += JSON.stringify(short.later) === JSON.stringify(full.later);
    }
    return result;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const [start = 61000, games = 500, version = 10, size] = process.argv.slice(2).map(Number);
    console.log(JSON.stringify((size === undefined ? [8, 9, 10, 12] : [size]).map(n => compareReports(n, start, games, version)), null, 2));
}
