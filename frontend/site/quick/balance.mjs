// Offline only. Evaluate after a natural end; never feed the result or roles back to the bots.
import { pathToFileURL } from "node:url";
import { playTurn } from "./game.js";

export function sample(count, seed, version) {
    const game = { mode: "watch", count, seed, bot_version: version, role: null, moves: [] };
    let snapshot;
    while (!(snapshot = playTurn(game)).winner) {
        if (snapshot.prompt?.kind !== "CONTINUE" || game.moves.length >= 10) throw Error("Unfinished replay");
        game.moves.push({ option: "next" });
    }
    const { players, events, winner } = snapshot;
    const end = events.at(-1);
    if (end.kind !== "end" || end.text === "max_days_reached") throw Error(`No natural end at ${count}/${seed}/${version}`);
    const wolf = seat => ["Werewolf", "WhiteWolfKing"].includes(players[seat - 1].role);
    const good = events.filter(e => e.kind === "vote" && e.phase === "DAY_VOTE" && !wolf(e.actor));
    const exiled = events.filter(e => e.kind === "death" && e.text.startsWith("被放逐"));
    return {
        lineup: players.map(p => p.role).join(","),
        winner, reason: end.text, days: end.day,
        firstAttack: events.find(e => e.kind === "skill" && e.text === "狼队决定夜袭").target,
        goodBallots: good.length, hits: good.filter(e => wolf(e.target)).length,
        exiles: exiled.length, wolfExiles: exiled.filter(e => wolf(e.target)).length,
        runoffs: events.filter(e => e.kind === "news" && e.text.includes("进入加赛")).length,
    };
}

function summarize(rows, seats, version) {
    const games = rows.length;
    const villageWins = rows.filter(g => g.winner === "village").length;
    const villageRate = villageWins / games;
    // Wilson score interval for this arm. It is not a confidence interval for paired differences.
    const z = 1.96, zz = z * z;
    const center = (villageWins + zz / 2) / (games + zz);
    const margin = z * Math.sqrt(villageWins * (1 - villageRate) + zz / 4) / (games + zz);
    const village95 = [villageWins ? center - margin : 0, villageWins === games ? 1 : center + margin];
    const firstAttacks = Array(seats).fill(0), endings = {};
    const bySeat = Array.from({ length: seats }, (_, i) => ({
        seat: i + 1, wolfGames: 0, wolfWins: 0, villageGames: 0, villageWins: 0,
    }));
    let seerAttacks = 0;
    const totals = { days: 0, goodBallots: 0, hits: 0, exiles: 0, wolfExiles: 0, runoffs: 0 };
    for (const row of rows) {
        const roles = row.lineup.split(",");
        if (roles[row.firstAttack - 1] === "Seer") seerAttacks++;
        roles.forEach((role, i) => {
            const camp = role === "Werewolf" || role === "WhiteWolfKing" ? "wolf" : "village";
            bySeat[i][camp + "Games"]++;
            if (row.winner === camp) bySeat[i][camp + "Wins"]++;
        });
        firstAttacks[row.firstAttack - 1]++;
        endings[row.reason] = (endings[row.reason] ?? 0) + 1;
        for (const key of Object.keys(totals)) totals[key] += row[key];
    }
    return { version, games, villageWins, wolfWins: games - villageWins, villageRate, village95, firstAttacks,
        bySeat, seerAttacks, otherAttacks: games - seerAttacks, endings, ...totals };
}

export function compareBoards(start = 10000, n = 500, oldVersion = 6, newVersion = 10) {
    if (![start, n, oldVersion, newVersion].every(Number.isSafeInteger) || start < 0 || n < 1 || start + n > 2 ** 32 ||
        [oldVersion, newVersion].some(v => v < 1 || v > 10)) throw RangeError("Expected uint32 seeds and supported versions");
    return [8, 9, 10, 12].map(seats => {
        const before = [], after = [];
        let wolfToVillage = 0, villageToWolf = 0;
        for (let seed = start; seed < start + n; seed++) {
            const a = sample(seats, seed, oldVersion), b = sample(seats, seed, newVersion);
            if (a.lineup !== b.lineup) throw Error("Paired deal changed");
            before.push(a);
            after.push(b);
            if (a.winner !== b.winner) {
                if (a.winner === "wolf") wolfToVillage++;
                else villageToWolf++;
            }
        }
        return { seats, start, wolfToVillage, villageToWolf,
            baseline: summarize(before, seats, oldVersion), candidate: summarize(after, seats, newVersion) };
    });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
    console.log(JSON.stringify(compareBoards(...process.argv.slice(2).map(Number)), null, 2));
