import { useState } from "react";
import { Modal } from "./Shell";
import type { votePlan } from "./votePlan";

type Props = { plan: ReturnType<typeof votePlan>; selected?: number | null; close: () => void };

export function VoteScratchpad({ plan, selected, close }: Props) {
  const [guesses, setGuesses] = useState(plan.pledges);
  const { rows, unknown, remaining } = plan.calculate(guesses);
  const mine = plan.weight(plan.human);
  return (
    <Modal title="试排票型" close={close}>
      <div className="votePad">
        <p>
          {plan.runoff
            ? "加赛席不投票。"
            : Object.keys(plan.pledges).length
              ? "当面报过的票已填入，可改。"
              : "试着猜几个人的票向。"}
          只做假设，关掉就清空，不会投票。
        </p>
        {plan.others.length > 0 && (
          <>
            <div className="between">
              <h3>假如他们这样投</h3>
              <button type="button" onClick={() => setGuesses(plan.pledges)}>重置</button>
            </div>
            <div className="voteGuesses">
              {plan.others.map((seat) => (
                <label key={seat}>
                  <span>
                    {seat} 号{seat === plan.sheriff && " · 警长"}
                    {plan.pledges[seat] && <em>报 {plan.pledges[seat]}</em>}
                  </span>
                  <select
                    aria-label={seat + " 号假设投向"}
                    value={guesses[seat] || 0}
                    onChange={(e) => setGuesses({ ...guesses, [seat]: Number(e.target.value) })}
                  >
                    <option value={0}>未设</option>
                    {plan.optionsFor(seat).map((s) => <option value={s} key={s}>投 {s} 号</option>)}
                  </select>
                </label>
              ))}
            </div>
          </>
        )}
        <div className="between">
          <h3>算上我的 {mine} 票</h3>
          <output>{unknown ? `${unknown} 席未设 · 还差 ${remaining} 票` : "假设已填齐"}</output>
        </div>
        <table>
          <thead>
            <tr><th>我投</th><th>该席票数</th><th>{unknown ? "仅看已填的票" : "按假设计票"}</th></tr>
          </thead>
          <tbody>
            {rows.map(({ target, before, votes, result }) => (
              <tr key={target} aria-current={target === selected ? "true" : undefined}>
                <th scope="row">{target} 号</th>
                <td>{before} → {votes}</td>
                <td>{result}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <button type="button" className="lineBtn" onClick={close}>回到牌桌</button>
      </div>
    </Modal>
  );
}
