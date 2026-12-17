import { useState } from "react";
import { chime } from "./Shell";

// Hand-picked, anonymized first rounds. No role, identity or live game state.
// Each source row is [voter, target]. Moves change just the indicated ballot.
type Pair = [number, number];
type Puzzle = { title: string; sheriff: number; votes: Pair[]; moves: Pair[]; clue: string };

const puzzles: Puzzle[] = [
  {
    title: "渡船只剩三人", sheriff: 5,
    votes: [[5, 6], [6, 5], [9, 5]],
    moves: [[5, 9], [9, 6]],
    clue: "5 号手里的警徽值半张额外的票。要救他，先看谁原本投了他。",
  },
  {
    title: "夜市的僵局", sheriff: 8,
    votes: [[1, 8], [3, 9], [4, 9], [6, 8], [7, 8], [8, 1], [9, 8]],
    moves: [[7, 9], [9, 1], [3, 8]],
    clue: "把领先者的一票移给第二名，两人的票差会缩小两票。",
  },
  {
    title: "半票定生死", sheriff: 3,
    votes: [[2, 7], [3, 2], [4, 3], [5, 2], [7, 2]],
    moves: [[5, 7], [4, 7], [3, 7]],
    clue: "普通票转投只能缩小两票差距。换成警长改票呢？",
  },
  {
    title: "最后的证人", sheriff: 3,
    votes: [[3, 7], [4, 7], [5, 7], [7, 3]],
    moves: [[3, 4], [4, 3], [5, 3]],
    clue: "3 号手里有 1.5 票，却不能把这张票投给自己。",
  },
];

function tally(puzzle: Puzzle, move?: Pair) {
  const totals = new Map<number, number>();
  for (const [voter, original] of puzzle.votes) {
    const seat = move?.[0] === voter ? move[1] : original;
    totals.set(seat, (totals.get(seat) ?? 0) + (voter === puzzle.sheriff ? 1.5 : 1));
  }
  return [...totals].sort(([a, x], [b, y]) => y - x || a - b);
}

export default function BallotCases({ hidden, close }: { hidden: boolean; close: () => void }) {
  const [index, setIndex] = useState(0);
  const [choice, choose] = useState<number>();
  const puzzle = puzzles[index];
  const original = tally(puzzle);
  const leader = original[0][0];
  const move = choice === undefined ? undefined : puzzle.moves[choice];
  const counts = move ? tally(puzzle, move) : original;
  const tied = counts[0][1] === counts[1]?.[1];
  const solved = choice === -1
    ? puzzle.moves.every(m => {
        const [top, second] = tally(puzzle, m);
        return top[0] === leader && top[1] !== second?.[1];
      })
    : !!move && (tied || counts[0][0] !== leader);
  const last = index === puzzles.length - 1;
  const result = choice === -1
    ? "换哪张都救不了，" + leader + " 号仍是最高票。"
    : tied ? "最高票并列，进入加赛。" : counts[0][0] + " 号出局。";

  return (
    <section hidden={hidden} className="villageCase ballotCase">
      <h3>第 {index + 1} / {puzzles.length} 题 · {puzzle.title}</h3>
      <p>原局 {leader} 号出局。选一种改票救下他，逼出加赛也算。警长 {puzzle.sheriff} 号有 1.5 票，不能自投。</p>
      <div className="voteSlips" aria-label="公开票型">
        {puzzle.votes.map(([voter, target]) => (
          <span key={voter} className={move?.[0] === voter ? "inkChange" : ""}>
            {voter === puzzle.sheriff && "警"}{voter} → {move?.[0] === voter ? move[1] : target}
          </span>
        ))}
      </div>
      <div className="voteBars" aria-label="当前票数">
        {counts.map(([seat, n]) => (
          <div key={seat} className={n === counts[0][1] ? "inkChange" : ""}>
            <span>{seat} 号</span>
            <i aria-hidden style={{ width: (100 * n) / (puzzle.votes.length + 0.5) + "%" }} />
            <span>{n} 票</span>
          </div>
        ))}
      </div>
      <div className="voteMoves">
        {[...puzzle.moves.map(([a, b]) => a + " 号改投 " + b + " 号"), "一票改不了"].map((text, i) => {
          const id = i === puzzle.moves.length ? -1 : i;
          return (
            <button key={text} aria-pressed={choice === id} disabled={solved} onClick={() => choose(id)}>
              {text}
            </button>
          );
        })}
      </div>
      <p role="status">{choice === undefined ? "每次尝试都从原票开始，其余人的票不动。" :
        (solved ? "答对了！" + result : "再想想。" + (move ? result : "")) + puzzle.clue}</p>
      {solved && <div className="caseActions">
        <button className="goldBtn" onClick={() => {
          if (last) return close();
          choose(undefined);
          setIndex(index + 1);
          chime(523);
        }}>{last ? "回村" : "下一题"}</button>
      </div>}
    </section>
  );
}
