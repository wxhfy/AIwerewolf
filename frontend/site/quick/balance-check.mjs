import assert from "node:assert/strict";
import { compareBoards, sample } from "./balance.mjs";

const reports = compareBoards(0, 8, 7, 8);
assert.deepEqual(reports.map(r => r.seats), [8, 9, 10, 12]);
for (const { seats, baseline, candidate, wolfToVillage, villageToWolf } of reports) {
    for (const result of [baseline, candidate]) {
        assert.equal(result.games, 8);
        assert.equal(result.villageWins + result.wolfWins, 8);
        assert.equal(Object.values(result.endings).reduce((a, b) => a + b, 0), 8);
        assert.ok(result.goodBallots >= result.hits && result.goodBallots > 0);
        assert.ok(result.wolfExiles <= result.exiles);
        assert.equal(result.firstAttacks.length, seats);
        assert.equal(result.firstAttacks.reduce((a, b) => a + b, 0), 8);
        assert.ok(result.village95[0] <= result.villageRate && result.villageRate <= result.village95[1]);
    }
    assert.equal(candidate.villageWins - baseline.villageWins, wolfToVillage - villageToWolf);
}
assert.deepEqual(sample(8, 42, 8), sample(8, 42, 8));
for (const invalid of [[-1, 1], [2**32 - 1, 2], [0, 0], [0, 1.5], [0, 1, 6, 999]])
    assert.throws(() => compareBoards(...invalid));

// The table win rate alone can mask a seat whose pack always uses the same plan.
for (const { seats, baseline, candidate } of compareBoards(81100, 12, 8, 9)) {
    const wolves = {8: 2, 9: 3, 10: 3, 12: 4}[seats];
    assert.deepEqual(baseline.bySeat.map(s => s.wolfGames), candidate.bySeat.map(s => s.wolfGames));
    for (const result of [baseline, candidate]) {
        const sum = key => result.bySeat.reduce((n, s) => n + s[key], 0);
        assert.equal(result.bySeat.length, seats);
        assert.equal(sum("wolfGames"), wolves * result.games);
        assert.equal(sum("wolfWins"), wolves * result.wolfWins);
        assert.equal(sum("villageWins"), (seats - wolves) * result.villageWins);
        assert.equal(result.seerAttacks + result.otherAttacks, result.games);
        result.bySeat.forEach((s, i) => {
            assert.equal(s.seat, i + 1);
            assert.equal(s.villageGames + s.wolfGames, result.games);
            assert(s.villageGames >= result.firstAttacks[i]);
            assert(s.villageWins <= s.villageGames && s.wolfWins <= s.wolfGames);
        });
    }
    if (seats >= 10) assert.deepEqual({ ...baseline, version: 9 }, candidate);
}

// The new dialogue responds to human challenges only. Unattended tables must not drift.
for (const { baseline, candidate } of compareBoards(4620, 10, 9, 10)) {
    assert.deepEqual({ ...baseline, version: 10 }, candidate);
}
