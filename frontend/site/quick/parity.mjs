// Check a generated JSONL corpus from parity.py, streamed or saved on disk.
import assert from "node:assert/strict";
import { createReadStream } from "node:fs";
import { createInterface } from "node:readline";
import { isDeepStrictEqual } from "node:util";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { compareBranches, playTurn } from "./game.js";

const replay = await build({
  stdin: {
    contents: 'export { voteTrial } from "./ballotReplay"; export { ballotRounds } from "./narration"; export { impact, choicesAfter } from "./branchImpact";',
    resolveDir: fileURLToPath(new URL("../../components/table/", import.meta.url)),
  },
  tsconfig: fileURLToPath(new URL("../../tsconfig.json", import.meta.url)),
  bundle: true,
  write: false,
  format: "esm",
});
const moduleUrl = "data:text/javascript;base64," + Buffer.from(replay.outputFiles[0].contents).toString("base64");
const { ballotRounds, voteTrial, impact, choicesAfter } = await import(moduleUrl);

function checkReplaySteps() {
  const game = {
    seed: 1274836067, count: 9, mode: "watch", bot_version: 6, moves: [{ option: "next" }, { option: "next" }],
  };
  const table = playTurn(game);
  const replay = (...edits) => compareBranches(game, table, 35, 2, { path: "changed", edits }).changed;
  const base = replay();
  const pk = { day: 1, round: "pk", seat: 1, option: "vote:2" };
  const after = replay(pk);
  const choices = choicesAfter(base);
  assert.equal(choices[0].round, "pk");
  assert.equal(choices[0].weight, 1.5);
  assert.deepEqual(choices[0].options, ["vote:2", "vote:5"]);
  assert(choicesAfter(after, pk).every(c => c.day > 1));
  for (const bad of [{ seat: 5 }, { round: "vote" }, { option: "vote:3" }, { option: "vote:5" }]) {
    assert.throws(() => replay({ ...pk, ...bad }));
  }
  assert.throws(() => replay(pk, pk));
  const altered = { ...base, attacks: { 2: 3 } };
  assert.deepEqual(impact(base, altered, table.players), [
    { time: 4, key: "第 2 夜 · 夜袭", before: "6 号", after: "3 号" },
  ]);
  assert.deepEqual(impact(base, base, table.players), []);
  assert.deepEqual(table, playTurn(game));
}
checkReplaySteps();

function compareFlips(table, cases) {
  const rounds = ballotRounds(table.events);
  for (const { day, pk, edits } of cases) {
    const index = rounds.findIndex(r => {
      const vote = r.targets.values().next().value[0];
      return vote.day === day && vote.text === (pk ? "加赛" : "放逐");
    });
    if (index < 0) throw new Error("Missing vote on day " + day);
    const trial = voteTrial(rounds[index], rounds[index - 1], table.players, table.events);
    const actual = (trial?.choices ?? []).flatMap(v => trial.alternatives(v).map(target => {
      const result = trial.calculate(v.actor, target);
      return [v.actor, target, result.resolution, Object.fromEntries(result.tally)];
    }));
    if (!isDeepStrictEqual(actual, edits)) throw new Error(firstDifference(edits, actual, "day " + day + " flips"));
    flips += edits.length;
  }
}

const describe = value => (JSON.stringify(value) ?? "missing").slice(0, 240);

function firstDifference(expected, actual, path = "table") {
  if (expected && actual && typeof expected === "object" && typeof actual === "object") {
    const keys = new Set([...Object.keys(expected), ...Object.keys(actual)]);
    for (const key of keys) {
      if (!Object.hasOwn(expected, key) || !Object.hasOwn(actual, key) || !isDeepStrictEqual(expected[key], actual[key])) {
        const suffix = Array.isArray(expected) ? "[" + key + "]" : "." + key;
        return firstDifference(expected[key], actual[key], path + suffix);
      }
    }
  }
  return path + ": Python " + describe(expected) + ", JS " + describe(actual);
}

const input = process.argv[2] ? createReadStream(process.argv[2]) : process.stdin;
let turns = 0, games = 0, flips = 0, pairs = 0, nights = 0, ballots = 0, ties = 0;
for await (const line of createInterface({ input, crlfDelay: Infinity })) {
  const { game, expected, flips: cases = [], branches = [], plan_branch } = JSON.parse(line);
  turns++;
  try {
    const actual = playTurn(game);
    if (!isDeepStrictEqual(expected, actual)) throw new Error(firstDifference(expected, actual));
    // IndexedDB's existing save compatibility check compares serialized event prefixes.
    for (let i = 0; i < expected.events.length; i++) {
      if (JSON.stringify(expected.events[i]) !== JSON.stringify(actual.events[i])) {
        throw new Error("table.events[" + i + "]: field order differs from the saved timeline");
      }
    }
    if (actual.winner) {
      compareFlips(actual, cases);
      for (const [seq, target, pair] of branches) {
        const result = compareBranches(game, actual, seq, target);
        if (!isDeepStrictEqual(pair, result)) throw new Error(firstDifference(pair, result, "branches." + seq));
        pairs++;
      }
      if (plan_branch) {
        const [seq, target, plan, expected] = plan_branch;
        const result = compareBranches(game, actual, seq, target, plan);
        if (!isDeepStrictEqual(expected, result)) throw new Error(firstDifference(expected, result, "plan_branch"));
        for (const edit of plan.edits) {
          if (edit.round === "pk") ties++;
          else if (edit.round === "vote") ballots++;
          else nights++;
        }
      }
      games++;
    }
  } catch (error) {
    console.error("Mismatch at line " + turns + ", revision " + expected.revision + ": " + error.message);
    console.error("Reproduce with playTurn(" + JSON.stringify(game) + ")");
    process.exit(1);
  }
}
if (!turns) throw new Error("Empty parity corpus");
console.log("JS matched " + turns + " snapshots, " + games + " complete games, " + flips + " ballot edits, " + pairs + " paired continuations, " + nights + " night edits, " + ballots + " later votes, " + ties + " revotes");
