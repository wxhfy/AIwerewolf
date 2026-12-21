import { useState } from "react";
import type { Option, Player } from "./model";

const orders = { plot: "商量夜袭", bluff: "安排悍跳", gold: "发金水", cover: "请人掩护" };
type Order = keyof typeof orders;
export const councilOrder = (o: Option) => Object.hasOwn(orders, o.type);

export function PackCouncil({
  options,
  players,
  busy,
  send,
}: {
  options: Option[];
  players: Player[];
  busy: boolean;
  send: (id: string) => void;
}) {
  const choices = options.filter(councilOrder);
  const [active, switchTo] = useState(choices[0]?.type as Order);
  const [actor, assign] = useState("");
  const [target, choose] = useState("");
  if (!choices.length) return null;
  const order = choices.some(o => o.type === active) ? active : choices[0].type as Order;
  const jump = order === "bluff" || order === "gold";
  const available = choices.filter((o) => o.type === order);
  const wolves = [...new Set(available.map((o) => o.id.split(":")[1]))];
  const speaker = wolves.includes(actor) ? actor : wolves[0];
  const targets =
    jump ? available.filter((o) => o.id.startsWith(order + ":" + speaker + ":")) : available;
  const selected = targets.find((o) => o.id === target) || targets[0];
  const name = (seat: string) => seat + " 号 " + players[Number(seat) - 1].name;
  return (
    <section className="council" aria-label="狼队密议">
      <div className="orderTabs">
        <strong>狼队密议</strong>
        {(Object.keys(orders) as Order[])
          .filter((key) => choices.some((o) => o.type === key))
          .map((key) => (
            <button
              type="button"
              key={key}
              aria-pressed={order === key}
              disabled={busy}
              onClick={() => {
                switchTo(key);
                assign("");
                choose("");
              }}
            >
              {orders[key]}
            </button>
          ))}
      </div>
      <div className="plan">
        {jump && (
          <select
            value={speaker}
            aria-label="悍跳队友"
            disabled={busy}
            onChange={(e) => {
              assign(e.target.value);
              choose("");
            }}
          >
            {wolves.map((p) => (
              <option value={p} key={p}>
                {name(p)}
              </option>
            ))}
          </select>
        )}
        <span>{order === "plot" ? "提议夜袭" : order === "cover" ? "白天力保" : order === "gold" ? "假验好人" : "报查杀"}</span>
        <select
          value={selected.id}
          aria-label="密议目标"
          disabled={busy}
          onChange={(e) => choose(e.target.value)}
        >
          {targets.map((o) => (
            <option value={o.id} key={o.id}>
              {name(o.id.split(":").at(-1)!)}
            </option>
          ))}
        </select>
        <button className="sealOrder" disabled={busy} onClick={() => send(selected.id)}>
          {order === "plot" ? "听听队友" : "约定战术"}
        </button>
      </div>
      <small>
        仅狼队可见 ·{" "}
        {order === "plot" ? "提议后仍需投票，也可直接夜袭。" : order === "gold"
          ? "队友将冒充预言家保一名同伴。若同伴翻狼，报验人也会被怀疑。"
          : "每晚一种战术，相关玩家存活才生效。"}
      </small>
    </section>
  );
}
