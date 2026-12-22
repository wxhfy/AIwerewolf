import { digits, numbers, report } from "../../lib/publicReport.mjs";
import type { Turn } from "./model";

const phases = new Set(["DAY_SPEECH", "DAY_BADGE_SPEECH", "DAY_PK_SPEECH", "DAY_SHERIFF_CLOSING", "DAY_LAST_WORDS"]);
const declared = /^我[是跳]预言家[。，,:：\s]*(?:查杀\s*(\d{1,2})\s*号|验了\s*(\d{1,2})\s*号[，,]\s*是好人|金水\s*(\d{1,2})\s*号)(?=[，,。！!；;]|$)/;

type Report = Pick<Turn, "day" | "seq" | "text"> & {
  actor: number; target: number; claim: "查杀" | "金水"; notes: string[];
};

// The journal receives only the visible prefix. It never needs a roster of roles or a private check.
export function publicReports(visible: Turn[], seats: number): Report[] {
  const rows: Report[] = [];
  const checks = new Map<number, Map<number, Report["claim"]>>();
  for (const { kind, phase, actor, text, day, seq, private: privateTurn } of visible) {
    if (privateTurn !== false || kind !== "speech" || !phases.has(phase) || !actor || actor > seats || actor < 1) continue;
    if (/才怪|开玩笑|这(?:话|句|句话)?是.{1,6}说的/.test(text)) continue;
    const line = report(digits(numbers(text.trim())), 8);
    const match = declared.exec(line);
    if (!match) continue;
    // The table's own "先把这张金水记下来" refers to the same declaration.
    const suffix = line.slice(match[0].length).replace("先把这张金水记下来。", "");
    if (/查杀|金水|验了/.test(suffix)) continue;
    const target = Number(match[1] || match[2] || match[3]);
    if (target === actor || target < 1 || target > seats) continue;
    const claim = match[1] ? "查杀" : "金水";
    const prior = checks.get(actor) ?? new Map<number, Report["claim"]>();
    const notes: string[] = [];
    if (prior.has(target) && prior.get(target) !== claim) notes.push("同一人对这一席改口");
    if (!prior.has(target) && prior.size >= day) notes.push("报过的不同目标超过已过夜数");
    for (const [other, results] of checks) {
      if (other !== actor && results.has(target) && results.get(target) !== claim) {
        notes.push(`与 ${other} 号的说法相反`);
      }
    }
    prior.set(target, claim);
    checks.set(actor, prior);
    rows.push({ actor, target, day, seq, text, claim, notes });
  }
  return rows;
}
