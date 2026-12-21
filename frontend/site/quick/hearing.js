import { publicStance } from "./bot.js";

export function hearingPlan(events, day, human, voters, alive, version) {
    if (!alive.has(human)) return null;
    const positions = new Map();
    for (const event of events) {
        if (!voters.has(event.actor) || event.day !== day || event.kind !== "speech" ||
            event.private || event.addressed || !["DAY_SPEECH", "DAY_SHERIFF_CLOSING"].includes(event.phase)) continue;
        const subject = event.retort || event.pledge || publicStance(event.text, version);
        if (subject && subject !== event.actor) positions.set(event.actor, { subject, seq: event.seq });
    }
    const recent = [...positions].sort((a, b) => b[1].seq - a[1].seq);
    for (const [challenger, position] of recent) {
        if (challenger === human || position.subject !== human) continue;
        const evidence = new Map();
        for (const [actor, { subject, seq }] of recent) {
            if (actor === human || actor === challenger || subject === human || subject === challenger || !alive.has(subject)) continue;
            if (!evidence.has(subject)) evidence.set(subject, { seq, subject, support: 0 });
            evidence.get(subject).support++;
        }
        if (evidence.size) return { challenger, evidence: [...evidence.values()].slice(0, 2) };
    }
    return null;
}
