import type { Table } from "./model";
import { TableError } from "./errors";

export const browserOnly = false;
// Service tables are always created by the API, without a browser runtime.
export async function waitForTable() {
  return true;
}
const api = "/api/v1/tables";

export async function modelOpponentAvailable(): Promise<boolean> {
  try {
    const res = await fetch(api + "/capabilities", { cache: "no-store", signal: AbortSignal.timeout(4000) });
    return res.ok && (await res.json()).model_opponent === true;
  } catch {
    // Older and offline servers must not block the ordinary table.
    return false;
  }
}

export async function post(path: string, payload: object) {
  const res = await fetch(api + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(15000),
  });
  const value = await res.json().catch(() => ({}));
  if (res.status === 429) {
    const after = Number(res.headers.get("Retry-After"));
    const seconds = Number.isSafeInteger(after) && after > 0 ? after : 3;
    throw new TableError(res.status, `操作太快，请在 ${seconds} 秒后再试。`, seconds);
  }
  if (!res.ok)
    throw new TableError(
      res.status,
      typeof value.detail === "string" ? value.detail : "牌桌暂时无法连接，请重试。",
    );
  return value;
}

// 每次命令只确认版本，事件与可操作选项以同一份服务端快照为准。
export async function load(id: string): Promise<Table> {
  const res = await fetch(api + "/" + id + "/stream", {
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok)
    throw new TableError(
      res.status,
      res.status === 404 ? "当前浏览器找不到这场对局。" : "暂时无法同步牌桌，请重试。",
    );
  const data = (await res.text()).split("\n").find((line) => line.startsWith("data: "));
  if (!data) throw new Error("未收到牌桌数据，请重试。");
  return JSON.parse(data.slice(6));
}

export type ReplayRound = "night" | "vote" | "pk";
export type ReplayPoint = { day: number; seat: number; round: ReplayRound };
export type ReplayEdit = ReplayPoint & { option: string };
type NightChoice = { day: number; seat: number; base: string; options: string[] };
type BallotChoice = NightChoice & { round: "vote" | "pk"; weight: number };
export type ReplayChoice = (NightChoice & { round: "night" }) | BallotChoice;
export type Forecast = {
  winner: NonNullable<Table["winner"]>;
  events: Table["events"];
  attacks?: Record<number, number>;
};
export type Alternative = Forecast & { option: string };
export type Branch = Forecast & {
  night_choices?: NightChoice[];
  ballot_choices?: BallotChoice[];
  alternatives?: Alternative[];
};
export type BranchPair = { control: Branch; changed: Branch };

export function compareBranches(
  id: string,
  voteSeq: number,
  target: number,
  plan?: { path: keyof BranchPair; edits: ReplayEdit[]; explore?: ReplayPoint },
): Promise<BranchPair> {
  return post("/" + id + "/branches", { vote_seq: voteSeq, target, plan });
}
