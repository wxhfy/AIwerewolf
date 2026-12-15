// Check a generated JSONL corpus from parity.py, streamed or saved on disk.
import { createReadStream } from "node:fs";
import { createInterface } from "node:readline";
import { isDeepStrictEqual } from "node:util";
import { playTurn } from "./game.js";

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
let turns = 0, games = 0;
for await (const line of createInterface({ input, crlfDelay: Infinity })) {
  const { game, expected } = JSON.parse(line);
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
    if (actual.winner) games++;
  } catch (error) {
    console.error("Mismatch at line " + turns + ", revision " + expected.revision + ": " + error.message);
    console.error("Reproduce with playTurn(" + JSON.stringify(game) + ")");
    process.exit(1);
  }
}
if (!turns) throw new Error("Empty parity corpus");
console.log("JS matched " + turns + " snapshots, " + games + " complete games");
