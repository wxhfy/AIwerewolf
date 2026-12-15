import { useState } from "react";
import { chime, Modal } from "./Shell";
import "./seals.css";

// Read across the three seals to solve each round, then down to read a signature.
const riddles = [
  ["人立左边，右守一寸。", "左边只有两笔。", "村付时", 1],
  ["挂帅的桂英，留下了她的姓。", "也在「肃」字之后。", "杨穆林", 1],
  ["三道横梁，一竖穿心，上下不出头。", "再添一点就成了美玉。", "王丰主", 0],
  ["从第三枚印的姓里，取最上面一笔。", "它是最小的正整数。", "丨一三", 1],
  ["在第三枚印的姓里，藏上一点。", "这点藏在右下方。", "生宝玉", 2],
  ["一半是木，一半是公，落雪时仍青。", "岁寒三友中，有一种树。", "柏杉松", 2],
  ["一封信，寄到三点水旁。", "信也叫「函」。", "海涵泽", 1],
  ["第二枚印的中字去掉一点，右边添一道令。", "和「珑」字并肩。", "玲邻铃", 0],
  ["三块山石，像「品」字一样垒起来。", "一石在上，两石在下。", "磊岩森", 0],
] as const;
const chapters = ["寻姓", "添字", "收印"];
const order = ["壹", "贰", "叁"];

export default function VillageTitle() {
  const [knocks, knock] = useState(0);
  const [open, show] = useState(false);
  const [found, write] = useState<string[]>([]);
  const [hint, reveal] = useState(false);
  const step = found.length;
  const clue = riddles[step];
  function tap() {
    chime(220 + knocks * 55);
    if (knocks < 2) knock(knocks + 1);
    else {
      if (knocks === 2) knock(3);
      show(true);
    }
  }
  function guess(index: number) {
    if (!clue) return;
    if (index !== clue[3]) return reveal(true);
    write([...found, clue[2][index]]);
    reveal(false);
    chime(step === riddles.length - 1 ? 523 : 330);
  }
  return (
    <>
      <h1>
        狼人杀
        <button type="button" className="seal" aria-label="月隐村印" title="印下藏字，叩三声" onClick={tap}>
          月隐村
        </button>
        <span className="sealWhisper" role="status">
          {knocks === 1 ? "再叩两声" : knocks === 2 ? "还差一声" : ""}
        </span>
      </h1>
      {open && (
        <Modal title="无名村志" close={() => show(false)}>
          <section className="sealBook">
            <p>{clue ? "三位造村人，各留一枚残印。循着字谜，补齐印文。" : "月隐村开发者"}</p>
            <div className="sealRack">
              {order.map((number, column) => (
                <div key={number} data-active={!!clue && step % 3 === column} data-complete={!clue}>
                  <small>{number}</small>
                  {chapters.map((chapter, row) => {
                    const glyph = found[row * 3 + column];
                    return glyph ? (
                      <span className="imprint" key={chapter}>{glyph}</span>
                    ) : (
                      <span key={chapter} aria-hidden="true">·</span>
                    );
                  })}
                </div>
              ))}
            </div>
            {clue ? (
              <>
                <div aria-live="polite" aria-atomic="true">
                  <b>{chapters[Math.floor(step / 3)]} · 印 {order[step % 3]}</b>
                  <p>{clue[0]}</p>
                </div>
                <div className="sealChoices">
                  {[...clue[2]].map((glyph, index) => (
                    <button key={index} onClick={() => guess(index)}>{glyph}</button>
                  ))}
                </div>
                <div className="sealHint" role="status">
                  {hint ? clue[1] : <button onClick={() => reveal(true)}>读一条旁注</button>}
                </div>
              </>
            ) : (
              <>
                <p role="status">三印俱全。多谢你，替我们补完这页村志。</p>
                <button className="lineBtn" onClick={() => write([])}>再猜一次</button>
              </>
            )}
          </section>
        </Modal>
      )}
    </>
  );
}
