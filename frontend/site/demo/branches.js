import { playTurn, compareBranches } from "../quick/game.js";
import { describe } from "../../components/table/narration";

const game = { mode: "watch", count: 10, seed: 1866542167, bot_version: 6, moves: Array(3).fill({ option: "next" }) };
const table = playTurn(game);
const ballot = table.events.find(e => e.kind === "vote" && e.day === 3 && e.actor === 4);
const quote = table.events.find(e => e.kind === "speech" && e.day === 3 && e.actor === 4);
document.querySelector("#quote").textContent = "「" + quote.text + "」";
const clue = table.events.find(e => e.kind === "speech" && e.day === 3 && e.actor === 10);
document.querySelector("#clue").textContent = "10 号说「" + clue.text + "」";
const buttons = document.querySelectorAll("[data-camp]");
const result = document.querySelector("#comparison");

function append(root, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    root.append(node);
    return node;
}

function render(id, title, arm, other) {
    const column = document.querySelector(id);
    column.replaceChildren();
    append(column, "small", title);
    append(column, "strong", arm.winner === "wolf" ? "狼队胜" : "好人胜");
    for (const e of arm.events) {
        if (e.kind === "badge") append(column, "p", e.actor + " 号传给 " + e.target + " 号");
        if (e.kind === "skill") append(column, "p", e.actor + " 号开枪带走 " + e.target + " 号");
        if (e.kind === "vote") {
            const line = append(column, "p", e.actor + " 号投 " + e.target + " 号 · " + e.weight + " 票");
            const opposite = other.events.find(v => v.kind === "vote" && v.day === e.day && v.actor === e.actor);
            if (opposite && opposite.target !== e.target) line.className = "shift";
        }
        if (e.day === 4 && e.kind === "death" && e.text.startsWith("被放逐")) append(column, "p", e.target + " 号" + e.text);
    }
    const details = append(column, "details", "");
    append(details, "summary", "看公开记录");
    const lines = append(details, "ol", "");
    for (const event of arm.events) {
        const prefix = event.kind === "speech" ? event.actor + " 号 · " : "";
        append(lines, "li", prefix + describe(event, table.players));
    }
}

for (const button of buttons) button.onclick = () => {
    const { control, changed } = compareBranches(game, table, ballot.seq, 8);
    for (const other of buttons) other.setAttribute("aria-pressed", String(button === other));
    const correct = button.dataset.camp === changed.winner;
    document.querySelector("#verdict").textContent = (correct ? "猜对了，" : "猜错了，") +
        (changed.winner === "wolf" ? "这次狼队翻盘。" : "好人仍然获胜。");
    render("#control", "原投 10 号", control, changed);
    render("#changed", "改投 8 号", changed, control);
    result.hidden = false;
    result.scrollIntoView({block:"start"});
};
document.querySelector("#reset").onclick = () => {
    result.hidden = true;
    for (const button of buttons) button.removeAttribute("aria-pressed");
    buttons[0].focus();
    window.scrollTo(0, 0);
};
