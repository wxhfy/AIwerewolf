import { compareBranches, playTurn } from "./quick/game.js";

// Keep simulation off the rendering thread. Only return the player's projection.
self.onmessage = ({ data }) => {
    try {
        const { id, game, branch } = data;
        const result = branch
            ? compareBranches(game, branch.table, branch.vote_seq, branch.target, branch.night_plan)
            : playTurn(game);
        postMessage({ id, result });
    } catch {
        postMessage({ id: data.id, error: "无法还原这一局，请回村重新开局。" });
    }
};
postMessage({ ready: true });
