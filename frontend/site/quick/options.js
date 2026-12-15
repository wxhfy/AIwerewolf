// Keep QuickTable._select's ids and ordering: saved moves reference ids, and
// the seeded strategy chooses by index even when several targets are equivalent.
const speech = new Set(["TALK", "BADGE_SPEECH", "PK_SPEECH", "SHERIFF_CLOSING", "LAST_WORDS"]);
const actions = {
    BADGE_ELECTION: "vote",
    VOTE: "vote",
    TRANSFER_BADGE: "vote",
    GUARD: "guard",
    WOLF_TEAM_VOTE: "attack",
    DIVINE: "divine",
    SHOOT: "shoot",
    BOOM: "boom",
};

function witchOptions(me, living, { attacked, canSave, canPoison }) {
    // The quick table permits self-rescue, but never both potions on one night.
    const options = [{ id: "witch:hold", type: "witch_hold", target: null }];
    if (canSave && attacked != null) {
        options.push({ id: `witch:save:${attacked}`, type: "witch_save", target: attacked });
    }
    if (canPoison) {
        for (const { seat } of living) {
            if (seat !== me.seat) options.push({ id: `witch:poison:${seat}`, type: "witch_poison", target: seat });
        }
    }
    return options;
}

export function optionsFor(kind, me, players, state) {
    if (speech.has(kind)) return [{ id: "talk", type: "talk", target: null }];
    const living = players.filter(p => p.alive);
    if (kind === "WITCH") return witchOptions(me, living, state);
    if (!Object.hasOwn(actions, kind)) throw new Error(`Unsupported werewolf decision request: ${kind}`);
    const type = actions[kind];
    const targets = living.filter(({ seat, role }) => {
        // Candidate lists restrict the target set, not its order. The caller
        // determines who may vote (including the all-candidates fallback).
        if (kind === "BADGE_ELECTION") return state.candidates.includes(seat);
        if (kind === "VOTE" && state.tied.length) return state.tied.includes(seat);
        if (kind === "GUARD") return seat !== state.previousGuard;
        if (kind === "WOLF_TEAM_VOTE") return role !== "Werewolf" && role !== "WhiteWolfKing" && seat !== me.seat;
        return seat !== me.seat;
    });
    const options = targets.map(({ seat }) => ({ id: `${type}:${seat}`, type, target: seat }));
    if (kind === "BOOM" || kind === "TRANSFER_BADGE" || !options.length) {
        options.push({ id: "skip", type: "skip", target: null });
    }
    return options;
}
