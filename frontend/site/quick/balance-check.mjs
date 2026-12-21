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
