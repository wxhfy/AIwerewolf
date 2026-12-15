import { playTurn } from "./quick/game.js";

// Keep simulation off the rendering thread. Only return the player's projection.
self.onmessage = ({ data }) => {
    try {
        postMessage({ id: data.id, result: playTurn(data.game) });
    } catch {
        postMessage({ id: data.id, error: "无法还原这一局，请回村重新开局。" });
    }
};
postMessage({ ready: true });
