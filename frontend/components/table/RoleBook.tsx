"use client";

import { useState } from "react";
import { Icon } from "./Icon";
import { Board, boards, Role, roles, wolf } from "./model";
import { Modal } from "./Shell";
import "./role-book.css";

const advice: Record<Role, string> = {
  Villager: "有人临时改票？下一轮问他，哪句话改变了他的判断。",
  Seer: "记下每晚查验的座号。公布结果时，按顺序说清你为什么选他们。",
  Witch: "先想想守卫会保护谁。同一人被守护又被解救，反而会出局。",
  Hunter: "记下谁说要投某人，最后却投了另一人。出局时再翻看票型。",
  Guard: "记下昨晚守过谁。预言家公开身份后，想想狼队今晚会选谁。",
  Idiot: "翻牌后仍能发言。请带头放逐你的人说明当时怀疑你的依据。",
  Werewolf: "同伴受到质疑时，先听清指控的依据。一起改票容易暴露关系。",
  WhiteWolfKing: "自爆会中止当天的放逐。若同伴即将被投出局，可以借此保住他。",
};
const filters = ["全部", "好人", "狼队"] as const;
type Filter = (typeof filters)[number];

function roster(filter: Filter) {
  return (Object.keys(advice) as Role[]).filter((role) => filter === "全部" || wolf(role) === (filter === "狼队"));
}

export default function RoleBook({
  onChoose,
  close,
}: {
  onChoose: (role: Role, board: Board) => void;
  close: () => void;
}) {
  const [filter, setFilter] = useState<Filter>("全部");
  const [role, setRole] = useState<Role>("Seer");
  const [preferred, setPreferred] = useState<Board>(boards[1]);
  const available = boards.filter((board) => board.roles.includes(role));
  const board = available.includes(preferred) ? preferred : available[0];
  const [name, ability, symbol] = roles[role];
  const isWolf = wolf(role);

  return (
    <Modal title="角色图鉴" close={close}>
      <div className="roleBook">
        <div className="bookIndex">
          <div className="bookFilter" role="group" aria-label="按阵营筛选">
            {filters.map((value) => (
              <button
                key={value}
                aria-pressed={filter === value}
                onClick={() => {
                  const list = roster(value);
                  if (!list.includes(role)) setRole(list[0]);
                  setFilter(value);
                }}
              >
                {value}
              </button>
            ))}
          </div>
          <div className="bookRoles" role="radiogroup" aria-label="查阅身份">
            {roster(filter).map((item) => (
              <label key={item}>
                <input
                  type="radio"
                  name="bookRole"
                  checked={role === item}
                  onChange={() => setRole(item)}
                />
                <Icon name={roles[item][2]} size={27} />
                {roles[item][0]}
              </label>
            ))}
          </div>
        </div>
        <section className="bookPage">
          <div aria-live="polite" aria-atomic="true">
            <div className="bookHeading" data-wolf={isWolf}>
              <span className="bookMark" aria-hidden="true">
                <Icon name={symbol} size={44} />
              </span>
              <div>
                <small>{isWolf ? "狼人阵营" : role === "Villager" ? "好人阵营 · 平民" : "好人阵营 · 神职"}</small>
                <h3>{name}</h3>
              </div>
            </div>
            <dl>
              <dt>能力</dt>
              <dd>{ability}</dd>
              <dt>胜利</dt>
              <dd>
                {isWolf
                  ? "人数追平好人，或让神职、平民任一方全员出局。十天仍未分胜负，狼队胜。"
                  : "十天内淘汰全部狼人。别让狼队追平人数，神职和平民也要各留至少一人。"}
              </dd>
              <dt>技巧</dt>
              <dd>{advice[role]}</dd>
            </dl>
          </div>
          <div className="bookCounts" role="group" aria-label="适用人数">
            <span>人数</span>
            {available.map((item) => (
              <button
                key={item.count}
                aria-pressed={item === board}
                onClick={() => setPreferred(item)}
              >
                {item.count} 人
              </button>
            ))}
          </div>
          <footer>
            <span>{board.name} · {board.count} 人</span>
            <button className="goldBtn" onClick={() => onChoose(role, board)}>
              选此身份 <Icon name="arrows" size={17} />
            </button>
          </footer>
        </section>
      </div>
    </Modal>
  );
}
