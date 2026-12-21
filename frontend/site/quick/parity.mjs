// Check a generated JSONL corpus from parity.py, streamed or saved on disk.
import { createReadStream } from "node:fs";
import { createInterface } from "node:readline";
import { isDeepStrictEqual } from "node:util";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { compareBranches, playTurn } from "./game.js";

const replay = await build({
  stdin: {
    contents: 'export { voteTrial } from "./ballotReplay"; export { ballotRounds } from "./narration";',
    resolveDir: fileURLToPath(new URL("../../components/table/", import.meta.url)),
  },
  bundle: true,
  write: false,
  format: "esm",
});
const moduleUrl = "data:text/javascript;base64," + Buffer.from(replay.outputFiles[0].contents).toString("base64");
const { ballotRounds, voteTrial } = await import(moduleUrl);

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
let turns = 0, games = 0, flips = 0, pairs = 0, nights = 0;
for await (const line of createInterface({ input, crlfDelay: Infinity })) {
  const { game, expected, flips: cases = [], branches = [], night_branch } = JSON.parse(line);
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
      if (night_branch) {
        const [seq, target, plan, expected] = night_branch;
        const result = compareBranches(game, actual, seq, target, plan);
        if (!isDeepStrictEqual(expected, result)) throw new Error(firstDifference(expected, result, "night_branch"));
        nights += plan.edits.length;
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
console.log("JS matched " + turns + " snapshots, " + games + " complete games, " + flips + " ballot edits, " + pairs + " paired continuations, " + nights + " night edits");
