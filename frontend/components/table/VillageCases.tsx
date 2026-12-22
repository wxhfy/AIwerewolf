import { useState } from "react";
import { browserOnly } from "@/components/table/transport";
import { chime, Modal } from "./Shell";
import BallotCases from "./BallotCases";
import "./village-cases.css";

// These are standalone logic puzzles. The roles and speech rules of a live
// match never enter this component. Numbers here are one-based seat numbers.
type Testimony = { quote: string; trueFor: (wolves: number[]) => boolean };

function accuses(seat: number, wolf: boolean): Testimony {
  return {
    quote: seat + " 号是" + (wolf ? "狼人" : "好人") + "。",
    trueFor: wolves => wolves.includes(seat) === wolf,
  };
}
function compares(a: number, b: number, same: boolean): Testimony {
  return {
    quote: a + " 号与 " + b + " 号" + (same ? "同阵营" : "分属两阵营") + "。",
    trueFor: wolves => (wolves.includes(a) === wolves.includes(b)) === same,
  };
}

const cases = [
  {
    title: "壹 · 渡口",
    count: 1,
    lines: [accuses(2, true), accuses(3, false), accuses(4, false), accuses(1, true)],
    hint: "若有人说另一位是好人，两人的阵营必然相同。试着连起三个人。",
    proof: "2 号认好 3 号，3 号又认好 4 号。三人必同阵营，而狼只有一个，故 1 号是狼。",
  },
  {
    title: "贰 · 茶棚",
    count: 2,
    lines: [accuses(2, false), accuses(3, true), compares(2, 5, false), compares(2, 1, true), compares(1, 4, false)],
    hint: "从 1 号的话判断他和 2 号的关系，再问自己，4 号说的是真话吗？",
    proof: "1、2 必同阵营，所以 4 号是好人。若 1、2 也是好人，3、5 就都是狼，但 3 号说的竟是真话。因此 1、2 才是狼。",
  },
  {
    title: "叁 · 山门",
    count: 2,
    lines: [compares(2, 5, false), accuses(3, true), compares(6, 4, false), accuses(5, false), compares(4, 1, false), compares(1, 2, false)],
    hint: "4、5 号同阵营。分别假设他俩都是好人或都是狼，看 1 号的身份会不会变。",
    proof: "4、5 同阵营。若两人都是狼，5 号说谎意味着 1 号也是狼，超过两只。故 4、5 都是好人，1 号是狼。他谎称 2、5 不同阵营，所以 2 号是好人，他指出的 3 号就是另一只狼。",
  },
];

export default function VillageCases({ close }: { close: () => void }) {
  const [ballots, showBallots] = useState(false);
  const [chapter, open] = useState(0);
  const [picked, mark] = useState<number[]>([]);
  const [note, write] = useState("");
  const [solved, solve] = useState(false);
  const story = cases[chapter];
  function select(seat: number) {
    write("");
    mark(picked.includes(seat) ? picked.filter(i => i !== seat) : [...picked, seat].slice(-story.count));
  }
  function check() {
    const wrong = story.lines.findIndex((line, i) => line.trueFor(picked) === picked.includes(i + 1));
    if (wrong >= 0) {
      const seat = wrong + 1;
      write("矛盾出在 " + seat + " 号。按你的选择，" +
        (picked.includes(seat) ? "他是狼，却说了真话。" : "他是好人，却说了假话。"));
      return;
    }
    solve(true);
    write("破案了！" + story.proof);
    chime(523);
  }
  function next() {
    if (chapter === cases.length - 1) return close();
    open(chapter + 1);
    mark([]);
    write("");
    solve(false);
  }
  return (
    <Modal title="村口推理" close={close}>
      <div className="caseModes" role="group" aria-label="推理题型">
        <button aria-pressed={!ballots} onClick={() => showBallots(false)}>辨认狼人</button>
        <button aria-pressed={ballots} onClick={() => showBallots(true)}>一票翻案</button>
      </div>
      {browserOnly && <a className="claimLink" href="#/case/claims">两位预言家</a>}
      <BallotCases hidden={!ballots} close={close} />
      <section key={chapter} className="villageCase" hidden={ballots}>
        <h3>{story.title} · {story.lines.length} 人 · {story.count} 狼</h3>
        <p>只在本谜题里，好人句句属实，狼人句句说谎。点选你怀疑的村民。</p>
        <div className="testimony">
          {story.lines.map(({ quote }, i) => (
            <button key={i} disabled={solved} aria-pressed={picked.includes(i + 1)} onClick={() => select(i + 1)}>
              <b>{i + 1} 号</b><q>{quote}</q><span>{picked.includes(i + 1) ? "狼" : ""}</span>
            </button>
          ))}
        </div>
        <p role="status">{note || "已标记 " + picked.length + " / " + story.count}</p>
        <div className="caseActions">
          {!solved && <button onClick={() => write(story.hint)}>提示</button>}
          <button className="goldBtn" disabled={!solved && picked.length !== story.count} onClick={solved ? next : check}>
            {solved ? (chapter === cases.length - 1 ? "回村" : "下一案") : "验明身份"}
          </button>
        </div>
      </section>
    </Modal>
  );
}
