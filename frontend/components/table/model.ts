import { getViewer } from "@/lib/viewer";
export const roles = {
  Villager: ["村民", "没有夜间技能。听发言，记票型，找出说谎的人。", "leaf"],
  Werewolf: ["狼人", "每晚和同伴投票夜袭，白天隐藏身份，争取放逐好人。", "wolf"],
  Seer: ["预言家", "每晚查验一人的阵营。你可以选择什么时候公开结果。", "eye"],
  Witch: ["女巫", "解药和毒药各一瓶，每夜最多用一瓶。留意同守同救。", "flask"],
  Hunter: ["猎人", "出局时可带走一人。中毒或胜负已定时可能无法发动。", "aim"],
  Guard: ["守卫", "每晚守护一人，可自守，不能连守。同守同救会使目标出局。", "shield"],
  WhiteWolfKing: ["白狼王", "参与狼队夜袭。发言后可以自爆，带走另一名玩家。", "crown"],
  Idiot: ["白痴", "首次被放逐时翻牌留场，此后失去投票权。", "mask"],
} as const;
export type Role = keyof typeof roles;
export type Mode = "play" | "watch";
const base: Role[] = ["Werewolf", "Seer", "Witch", "Hunter", "Villager"];
export const boards = [
  { count: 8, name: "入门局", info: "2 狼 · 4 神 · 2 民", roles: [...base, "Guard"] },
  { count: 9, name: "经典局", info: "3 狼 · 3 神 · 3 民", roles: base },
  { count: 10, name: "狼王局", info: "3 狼 · 4 神 · 3 民", roles: [...base, "Guard", "WhiteWolfKing"] },
  {
    count: 12,
    name: "进阶局",
    info: "4 狼 · 5 神 · 3 民",
    roles: [...base, "Guard", "WhiteWolfKing", "Idiot"],
  },
] as const;
export type Board = (typeof boards)[number];
export type Player = { seat: number; name: string; known?: boolean; role?: Role };
export type Turn = {
  seq: number;
  day: number;
  phase: string;
  kind: string;
  weight?: number;
  actor: number | null;
  target: number | null;
  text: string;
  private: boolean;
};
export type Option = { id: string; type: string; target: number | null };
export type Prompt = { kind: string; phase: string; options: Option[] };
export type Table = {
  players: Player[];
  human: number | null;
  revision: number;
  winner: "wolf" | "village" | null;
  prompt: Prompt | null;
  events: Turn[];
};
export const api = "/api/v1/tables";
export const wolf = (role?: Role) => role === "Werewolf" || role === "WhiteWolfKing";
export type Entry = { id: string; roomId?: string; count: number; mode: Mode; date: number; result?: string };
function historyKey() {
  return "moon.tables." + (sessionStorage.getItem("moon.reader") || "offline");
}
export function historyList(): Entry[] {
  try {
    return JSON.parse(localStorage.getItem(historyKey()) || "[]");
  } catch {
    return [];
  }
}
export function remember(entry: Entry) {
  const list = historyList().filter((i) => i.id !== entry.id);
  try {
    localStorage.setItem(historyKey(), JSON.stringify([entry, ...list].slice(0, 20)));
  } catch {
    /* 隐私浏览不阻止本次对局 */
  }
}
export class TableError extends Error {
  constructor(
    public status: number,
    message: string,
    public retrySeconds?: number,
  ) {
    super(message);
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
export async function createTable(board: Board, mode: Mode, role?: Role) {
  await getViewer();
  const { id } = await post("", { mode, count: board.count, role });
  remember({ id, mode, count: board.count, date: Date.now() });
  return "/table/" + id;
}
