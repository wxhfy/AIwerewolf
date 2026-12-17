import type { Role } from "@/components/table/model";

// Only published speech and resolved events. seq is the original public event number.
// A vote summary counts people, not the sheriff's weighted points.
interface ReplayStep {
  seq: number;
  day: number;
  phaseLabel: string;
  kind: "talk" | "vote" | "death" | "badge" | "night" | "prompt" | "shot";
  actor?: number;
  title?: string;
  target?: number;
  text: string;
}

interface ReplayPlayer {
  seat: number;
  name: string;
  role: Role;
  outAt?: number;
  finalScore: number;
}

const players: ReplayPlayer[] = [
  { seat: 1, name: "鲁西门", role: "Seer", outAt: 89, finalScore: 53.8 },
  { seat: 2, name: "司南", role: "Werewolf", outAt: 129, finalScore: 83.21 },
  { seat: 3, name: "白栖月", role: "Witch", outAt: 66, finalScore: 42.61 },
  { seat: 4, name: "云锦", role: "Villager", finalScore: 50.75 },
  { seat: 5, name: "卡卡", role: "Hunter", outAt: 126, finalScore: 86 },
  { seat: 6, name: "顾景行", role: "Werewolf", outAt: 108, finalScore: 69.06 },
  { seat: 7, name: "大壮", role: "Guard", finalScore: 70 },
];

const steps: ReplayStep[] = [
  { seq: 30, day: 1, phaseLabel: "夜晚 · 平安夜", kind: "night", title: "一枚警徽，三任主人", text: "七人入村，两狼藏身。第一夜无人出局。记住谁支持过谁，最后一夜轮到你做决定。" },
  { seq: 37, day: 1, phaseLabel: "竞选发言", kind: "talk", actor: 2, text: "刚才那点我没听出新线索。我想先看看谁愿意第一个把票亮出来。" },
  { seq: 44, day: 1, phaseLabel: "警长当选", kind: "badge", actor: 3, text: "4、5、6、7 号把四张竞选票全投给了白栖月。她拿到了第一枚警徽。" },
  { seq: 48, day: 1, phaseLabel: "白天发言", kind: "talk", actor: 6, text: "我同意5号的观点，我认为3号是真正想当警长的人。我投给了3号。" },
  { seq: 51, day: 1, phaseLabel: "追问", kind: "talk", actor: 2, text: "你说，鲁西门，为什么你投给了3号？" },
  { seq: 52, day: 1, phaseLabel: "白天发言", kind: "talk", actor: 3, text: "我先不拿自己的票作证。得把竞选时的支持和放逐时的怀疑分开看。" },
  { seq: 53, day: 1, phaseLabel: "回应", kind: "talk", actor: 1, text: "2号，你说的‘鲁西门’是提问者，我投给3号。因为我觉得白栖月可能不是狼人。" },
  { seq: 66, day: 1, phaseLabel: "放逐", kind: "vote", actor: 3, text: "2、4、5、6 号投了白栖月，1、3 号投了大壮，7 号投了顾景行。刚当选的警长出局。" },
  { seq: 71, day: 1, phaseLabel: "移交警徽", kind: "badge", actor: 3, target: 6, text: "白栖月把警徽交给了顾景行。刚刚投她出局的人，成了第二任警长。" },
  { seq: 89, day: 2, phaseLabel: "夜晚 · 出局", kind: "death", actor: 1, text: "这一夜，鲁西门出局。还剩 2、4、5、6、7 号。" },
  { seq: 97, day: 2, phaseLabel: "核对明票", kind: "talk", actor: 7, text: "票型我得更正一下。第1天放逐，1号投给了7号。" },
  { seq: 108, day: 2, phaseLabel: "放逐", kind: "vote", actor: 6, text: "4、5、7 号投了顾景行。2 号和 6 号一起投了大壮。第二任警长也被放逐。" },
  { seq: 113, day: 2, phaseLabel: "移交警徽", kind: "badge", actor: 6, target: 2, text: "顾景行把警徽交给了司南。两天里，司南和顾景行的放逐票都投向了同一个人。" },
  { seq: 127, day: 3, phaseLabel: "夜晚 · 猎人出局", kind: "prompt", actor: 5, text: "你是猎人卡卡。场上还剩三人，这一枪你选谁？" },
  { seq: 129, day: 3, phaseLabel: "夜晚 · 枪响", kind: "shot", actor: 5, target: 2, text: "卡卡开枪，带走了第三任警长司南。" },
];

export const demoReplay = {
  source: {
    gameId: "6c41a701-42a4-43c3-bada-e946205d2b4e",
    model: "Qwen2.5-1.5B-Instruct",
    finishedAt: "2026-12-17 13:04",
    scoreVersion: "v3-exile-opportunity",
  },
  result: { winnerLabel: "好人阵营胜利", mvp: "卡卡" },
  metrics: { decisions: 51, totalTokens: 148965, avgLatencyMs: 4972 },
  players,
  steps,
  chapters: [
    { label: "平安夜", stepIndex: 0, note: "本局为两狼、一民、预言家、女巫、猎人和守卫。" },
    { label: "警徽竞选", stepIndex: 1, note: "1、2、3 号参选，只有另外四人能投竞选票。" },
    { label: "首轮放逐", stepIndex: 7, note: "4、5、6 号先选 3 号当警长，又投她出局。3 号得 4 票，7 号得 2.5 票，6 号得 1 票。" },
    { label: "第二天", stepIndex: 10, note: "1 号没有警选投票权。首日放逐，1 号实际投了 7 号。" },
    { label: "第三夜", stepIndex: 13, note: "第二天，6 号以 3 票对 2.5 票出局。两次传徽，3 → 6 → 2。2 号和 6 号两次放逐都投了同一个人。" },
  ],
};
