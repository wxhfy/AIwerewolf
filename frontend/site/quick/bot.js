// Replay counterpart of backend/domains/werewolf/table_bot.py. The bot only
// consumes this seat's projected events, public roster and legal options.
import { Temperament, numbers, profile } from "./roleplay.js";
import answers from "../../../backend/domains/werewolf/table_lines.json" with { type: "json" };

const stance = /(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?(?:我(?:的|来|先|更|还是|也|会把)?|先)?(怀疑|质疑|查杀|票给|投|出|归票|想出|票先压在)\s*(\d{1,2})\s*号/g;
const declare = /(?:^|[，。！？；、,.!?;])\s*(?:我(?:今天|这轮)?|今天|这轮)(?:投|票给)\s*(\d{1,2})\s*号/g;
const vouch = /(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?我(?:先|愿意|想|来)?(?:保|力保|信)\s*(\d{1,2})\s*号/g;
const legacyStance = /(?:怀疑|查杀|票给|投|出|归票|质疑)\s*(\d{1,2})\s*号/g;
const commitment = new Set(["DAY_SPEECH", "DAY_SHERIFF_CLOSING", "DAY_PK_SPEECH"]);
const signature = text => text.replace(/\d+/g, "#");
const prefer = (items, test) => {
    const matches = items.filter(test);
    return matches.length ? matches : items;
};
const highest = (items, score) => items.reduce((best, item) => score(item) > score(best) ? item : best);
const move = (option, speech = "") => ({ option, speech });

// Python's \d and int() accept full-width and other decimal digits. Translate
// digits alone so the punctuation that delimits a public stance stays intact.
function decimalDigit(char) {
    if (char <= "9") return char;
    const code = char.codePointAt(0);
    let first = code;
    while (/\p{Nd}/u.test(String.fromCodePoint(first - 1))) first--;
    return String((code - first) % 10);
}

export const digits = text => text.replace(/\p{Nd}/gu, decimalDigit);

// Parse the speaker's own declaration. Never rewrite the recorded speech.
export function report(text, version = 7) {
    if (version < 8) return text;
    if (/(?:如果|假如|要是|[说“「])\s*我[是跳]预言家|^我[是跳]预言家。?[^。！!]*[？?]|撤回|说错|收回|口误|不对/.test(text))
        return text.replace(/我[是跳]预言家。?[^。！!？?]*/g, "");
    return text.replace(/^我[是跳]预言家[。，,:：\s]*我?(?:昨[晚夜]|首夜|第[一二三四五六七八九十\d]+夜)?我?((?:查验|验|查)[了过出到]?)?\s*(\d{1,2})\s*号[，,\s]*(?:结果)?是?(查杀|金水|好人|狼人?)(?=[。！!，,；;]|$)/, (line, verb, seat, result) =>
        !verb && !/查杀|金水/.test(result) ? line :
        "我是预言家，" + (/金水|好人/.test(result) ? "验了" + seat + "号，是好人" : "查杀" + seat + "号"));
}

export function publicStance(text, version) {
    return Number([...report(digits(numbers(text)), version).matchAll(stance)].at(-1)?.[2]) || null;
}

function observe({ events, day, me, players, version }) {
    const personality = version >= 5 ? new Temperament({ me, day, events }) : null;
    const legacy = version === 1;
    const seats = new Set(players.map(p => p.seat));
    const checks = new Map(), votes = new Map();
    const ballots = new Map(), witnesses = new Map(), disproved = new Set();
    let ballotDay, runoff;
    const claims = new Set(), cleared = new Set(), suspects = new Set();
    const pressure = [], evidence = [];
    const today = new Set(), mine = new Set();
    const debate = version >= 3;
    const stated = new Map(), broken = new Map(), refuted = new Map(), pointed = new Map(), accusers = new Map();
    const spoken = new Set();
    const vouches = new Map(), shield = new Map(), exposed = new Map();
    let recent, promised, pledge;

    for (const event of events) {
        const { actor, target, phase, kind } = event;
        if (kind === "check" && actor === me.seat) checks.set(target, event.text === "狼人");
        if (kind === "vote" && phase === "DAY_VOTE") {
            votes.set(actor, target);
            if (version >= 7) {
                const pk = event.text === "加赛";
                if (ballotDay !== event.day || runoff !== pk) ballots.clear();
                ballotDay = event.day;
                runoff = pk;
                ballots.set(actor, target);
            }
            if (debate && event.text !== "加赛") {
                const said = stated.get(event.day + ":" + actor);
                if (said && said !== target) broken.set(actor, [said, target]);
            }
        }
        if (kind === "death" && event.text.startsWith("被放逐，属于")) {
            const wolf = event.text === "被放逐，属于狼队";
            if (debate && wolf) for (const author of vouches.get(target) ?? []) exposed.set(author, target);
            if (debate && !wolf) for (const author of accusers.get(target) ?? []) refuted.set(author, target);
            if (version >= 7 && wolf) {
                disproved.add(target);
                for (const author of witnesses.get(target) ?? []) disproved.add(author);
            }
            const decided = ballotDay === event.day ? ballots : [];
            for (const [voter, candidate] of version >= 7 ? decided : votes) {
                const weight = target === candidate ? (wolf ? -2.5 : 0.55) : (wolf ? 1.5 : 0);
                evidence[voter] = (evidence[voter] ?? 0) + weight;
            }
        }
        if (kind !== "speech") continue;
        const text = report(digits(personality ? numbers(event.text) : event.text), version);
        const current = event.day === day;
        if (debate) {
            if (current) spoken.add(actor);
            for (const [, number] of text.matchAll(vouch)) {
                const backed = Number(number);
                if (!seats.has(backed) || actor === backed) continue;
                if (!vouches.has(backed)) vouches.set(backed, new Set());
                vouches.get(backed).add(actor);
                if (current) shield.set(backed, actor);
            }
            if (event.pledge) {
                stated.set(event.day + ":" + actor, event.pledge);
                if (actor === me.seat && current) pledge = event.pledge;
            } else if (phase === "DAY_SPEECH") {
                const key = event.day + ":" + actor;
                for (const [, number] of text.matchAll(declare)) {
                    const named = Number(number);
                    if (seats.has(named) && named !== actor && !stated.has(key)) stated.set(key, named);
                }
            }
        }
        const key = signature(version >= 8 ? event.text : text);
        if (current) today.add(key);
        if (actor === me.seat) mine.add(key);
        const seer = /我[是跳]预言家/.test(text);
        if (seer) {
            claims.add(actor);
            const good = legacy ? /验了(\d+)号，是好人/g : /验了\s*(\d{1,2})\s*号[，,]\s*是好人/g;
            for (const [, seat] of text.matchAll(good)) {
                const named = Number(seat);
                if (version < 7) cleared.add(named);
                else if (seats.has(named) && named !== actor) {
                    if (!witnesses.has(named)) witnesses.set(named, new Set());
                    witnesses.get(named).add(actor);
                }
            }
            if (legacy) for (const [, seat] of text.matchAll(/查杀(\d+)号/g)) suspects.add(Number(seat));
        }
        for (const match of text.matchAll(legacy ? legacyStance : stance)) {
            const accused = Number(match.at(-1));
            if (!seats.has(accused) || actor === accused) continue;
            personality?.remember(actor, accused, event.day);
            const verb = match[1];
            pressure[accused] = (pressure[accused] ?? 0) + (current ? 1 : 0.3);
            if (legacy ? text.includes("查杀") : verb === "查杀") {
                pressure[accused] += 1.6;
                if (seer && !legacy) {
                    suspects.add(accused);
                    if (debate) {
                        if (!accusers.has(accused)) accusers.set(accused, new Set());
                        accusers.get(accused).add(actor);
                    }
                }
            }
            if (!current) continue;
            if (debate) pointed.set(actor, accused);
            if (actor !== me.seat) recent = [actor, accused];
            else if (!legacy && !["怀疑", "质疑", "查杀"].includes(verb) && commitment.has(phase)) promised = accused;
        }
    }
    for (const seat of refuted.keys()) disproved.add(seat);
    if (version >= 7) {
        for (const seat of disproved) claims.delete(seat);
        for (const [seat, authors] of witnesses)
            if ([...authors].some(author => !disproved.has(author))) cleared.add(seat);
    }
    if (debate) for (const [seat, authors] of accusers) {
        if ([...authors].every(author => disproved.has(author))) suspects.delete(seat);
    }
    return { personality, stated, checks, votes, claims, cleared, suspects, pressure, evidence, today, mine, recent, promised,
        broken, refuted, pointed, spoken, pledge, shield, exposed, accusers };
}

function answer(rng, me, n, { checks, votes, suspects, pointed, spoken, promised, refuted, broken, accusers }) {
    let reason = "open", v, w;
    if (checks.get(n)) reason = "caught";
    else if (accusers.get(me)?.has(n)) reason = "deny";
    else if (refuted.has(n)) { reason = "refuted"; v = refuted.get(n); }
    else if (broken.has(n)) { reason = "broken"; [v, w] = broken.get(n); }
    else if (promised === n) reason = "promise";
    else if (pointed.get(n) === me) reason = "counter";
    else if (suspects.has(n)) reason = "suspect";
    else if (votes.has(n)) { reason = "voted"; v = votes.get(n); }
    else if (pointed.has(n)) { reason = "push"; v = pointed.get(n); }
    else if (!spoken.has(n)) reason = "quiet";
    return rng.choice(answers[reason]).replaceAll("{n}", n).replaceAll("{v}", v).replaceAll("{w}", w);
}

export function chooseMove(view) {
    const { kind, options, me, players, pack, rng, version, day } = view;
    if (!options.length) throw new RangeError("No legal bot action");
    const observed = observe(view);
    const { pressure, checks, votes, claims, evidence, suspects, cleared, pointed, broken, refuted, shield, exposed } = observed;
    let { pledge } = observed;
    let { promised } = observed;
    const { personality } = observed;
    const answering = ["pledge","retort"].includes(options[0].type);
    const revealed = version === 1 ? null : view.revealed;
    const others = players.filter(p => p.alive && p.seat !== me.seat).map(p => p.seat);
    const talk = options[0].type === "talk";
    const challenges = seat => observed.accusers.get(me.seat)?.has(seat) && !pack.includes(seat);
    const scores = [];
    for (const seat of others) {
        // Both draws always happen, even for zero pressure and revealed seats.
        let value = rng.random() * 2.5 + Math.min(pressure[seat] ?? 0, 3) * rng.uniform(0.25, 1.25);
        if (!pack.length) {
            value += evidence[seat] ?? 0;
            if (suspects.has(seat)) value += 6;
            if (cleared.has(seat) || claims.has(seat)) value -= 3.5;
        }
        if (version >= 3) {
            if (challenges(seat)) value += pack.length ? 7 : 14;
            if (!pack.length) {
                if (exposed.has(seat)) value += 3.4;
                const defender = shield.get(seat);
                if (defender && !refuted.has(defender) && !exposed.has(defender) && !broken.has(defender))
                    value -= me.seat % 3 !== 1 ? 1.6 : 0.45;
                if (shield.get(me.seat) === seat) value -= 0.85;
            }
            if (refuted.has(seat)) value += 11;
            if (broken.has(seat)) value += 2.4;
            if (pointed.get(seat) === me.seat) value += me.seat % 3 === 0 ? 1.8 : 0.6;
            if (pack.includes(seat)) value -= 12;
            if (personality) value += personality.bias(seat, observed);
        }
        if (checks.has(seat)) value += checks.get(seat) ? 20 : -10;
        if (pack.includes(seat)) value -= 8;
        if (votes.get(seat) === me.seat) value += 0.8;
        if (claims.has(seat) && me.role === "Seer") value += 10;
        scores[seat] = seat === revealed && (answering || !pack.length || kind === "VOTE" || talk) ? -Infinity : value;
    }
    let target = others.length ? highest(others, seat => scores[seat]) : me.seat;
    const challenged = challenges(target);
    if (personality && options[0].type === "retort") {
        personality.question = digits(personality.question);
        const [seat, line] = personality.retort(promised || target, others, observed, pack, revealed, version, digits);
        return move(options.find(o => o.target === seat), line + (personality.calls.size ? "" : `我投${seat}号。`));
    }
    if (answering) {
        if (others.includes(promised) && promised !== revealed && !checks.get(target) && !refuted.has(target) && !challenged) target = promised;
        return move(options.find(o => o.target === target), answer(rng, me.seat, target, observed));
    }
    if (challenged && kind === "VOTE") promised = target;
    if (personality?.position && view.phase !== "DAY_PK_SPEECH") pledge = personality.position;
    if (pledge && others.includes(pledge)) {
        const change = target !== pledge && (challenged || refuted.has(target) || checks.get(target) ||
            (suspects.has(target) && !suspects.has(pledge) && !pack.length) ||
            (pack.length && pressure[me.seat] && (pressure[target] ?? 0) > (pressure[pledge] ?? 0)));
        if (!change) target = pledge;
        promised = target;
    }
    if (talk) {
        if (version >= 3 && kind === "TALK" && view.phase === "DAY_SPEECH") {
            const n = target;
            let line;
            if (personality && !checks.size) {
                const plan = personality.plan;
                if (plan?.order === "gold" && plan.actor === me.seat && others.includes(plan.target) && !pack.some(s => claims.has(s)))
                    return move(options[0], clearance(me.seat, plan.target, pack.includes(n) ? null : n, observed.today));
                line = personality.speak(n, others, pack, observed);
                if (line && !observed.today.has(signature(line))) return move(options[0], line);
                line = undefined;
            }
            if (challenged && !checks.size) {
                if (pack.length && !pack.some(seat => claims.has(seat)) && !personality?.plan && rng.random() < 0.65)
                    return move(options[0], `${n}号先别急着要我的命。我跳预言家，查杀${n}号。今天就在我们俩里选。`);
                line = rng.choice(answers.deny).replaceAll("{n}", n);
            } else if (exposed.has(n) && !refuted.has(n))
                line = `${n}号，你保过的${exposed.get(n)}号翻狼了。那天你为什么那么信他？我投${n}号。`;
            else if (refuted.has(n)) line = `${refuted.get(n)}号翻的是好人。${n}号，那张查杀你怎么解释？我投${n}号。`;
            else if (broken.has(n)) {
                const [before, after] = broken.get(n);
                line = `${n}号，你说投${before}号，最后却投了${after}号。谁让你改的？`;
            } else if (pledge && !checks.get(n)) {
                line = n !== pledge
                    ? `我改主意了。刚才报的${pledge}号先放一放，我投${n}号。`
                    : `刚才问我那票，我还认。${n}号，要不要趁现在回我一句？`;
            } else if (!checks.size && shield.has(me.seat)) {
                line = `${shield.get(me.seat)}号，谢你替我说话。但我得自己选，我怀疑${n}号。`;
            } else if (!checks.size && shield.has(n) && shield.get(n) !== me.seat) {
                line = `${shield.get(n)}号保了${n}号。凭什么？这两个人的票我要放在一起看。`;
            } else if (pointed.get(n) === me.seat && !checks.size) {
                line = `${n}号，刚才你点我。要是我翻了好人，你明天准备怎么聊？我投${n}号。`;
            }
            if (line && !observed.today.has(signature(line))) return move(options[0], line);
        }
        return move(options[0], speak(view, observed, target));
    }
    let targets = options.filter(o => o.target != null);
    if (!targets.length) return move(options[0]);
    if (kind === "VOTE" && promised && promised !== revealed) {
        const choice = targets.find(o => o.target === promised);
        if (choice) return move(choice);
    }
    if (kind === "WITCH") {
        const save = options.find(o => o.type === "witch_save");
        if (save && (day === 1 || save.target === me.seat || rng.random() < 0.7)) return move(save);
        targets = targets.filter(o => o.type === "witch_poison" && o.target !== revealed);
        if (day < 2 || !targets.length || rng.random() > 0.5) return move(options[0]);
    } else if (kind === "DIVINE") {
        targets = prefer(targets, o => o.target !== revealed);
        targets = prefer(targets, o => !checks.has(o.target));
    } else if (kind === "WOLF_TEAM_VOTE") {
        if (personality?.intent) {
            const agreement = targets.find(o => o.target === personality.intent);
            if (agreement) return move(agreement);
        }
        const proposal = version >= 3 && view.events.find(e => e.day === day && e.private && e.kind === "skill" && e.text === "提议夜袭")?.target;
        if (proposal && rng.random() < (claims.has(proposal) ? 0.86 : 0.58)) {
            const agreement = targets.find(o => o.target === proposal);
            if (agreement) return move(agreement);
        }
        if (version >= 7 && day > 1 && [8, 10, 12].includes(players.length)) {
            const last = view.events.find(e => e.day === day - 1 && e.kind === "skill" && e.text === "狼队决定夜袭")?.target;
            targets = prefer(targets, o => !claims.has(o.target) || o.target === last);
            targets = prefer(targets, o => cleared.has(o.target) || o.target === last);
        } else if (rng.random() < 0.55) targets = prefer(targets, o => claims.has(o.target));
        return move(rng.choice(targets));
    } else if (kind === "BOOM") {
        if (rng.random() > (pressure[me.seat] ? 0.65 : 0.13)) return move(options.at(-1));
        if (version !== 1) {
            targets = targets.filter(o => !pack.includes(o.target));
            if (!targets.length) return move(options.at(-1));
            targets = prefer(targets, o => claims.has(o.target));
        }
    } else if (["GUARD", "TRANSFER_BADGE", "BADGE_ELECTION"].includes(kind)) {
        const confirmed = new Set();
        if (version !== 1) for (const [seat, wolf] of checks) if (!wolf) confirmed.add(seat);
        if (revealed) confirmed.add(revealed);
        if (version >= 4 && !pack.length && (kind === "TRANSFER_BADGE" || kind === "GUARD")) {
            const avoid = new Set([...refuted.keys(), ...(observed.accusers.get(me.seat) ?? [])]);
            for (const [seat, wolf] of checks) if (wolf) avoid.add(seat);
            if (kind === "TRANSFER_BADGE") avoid.add(votes.get(me.seat));
            const viable = targets.filter(o => confirmed.has(o.target) || !avoid.has(o.target));
            if (!viable.length && kind === "TRANSFER_BADGE") return move(options.find(o => o.target == null));
            if (viable.length) targets = viable;
        }
        const trusted = pack.length ? new Set(pack) : confirmed.size ? confirmed : claims;
        return move(rng.choice(prefer(targets, o => trusted.has(o.target))));
    }
    return move(highest(targets, o => scores[o.target] ?? 0));
}

function clearance(actor, seat, suspect, used) {
    const openings = [
        `我是预言家，昨晚验了${seat}号，是好人。`,
        `我跳预言家。验了${seat}号，是好人。先把这张金水记下来。`,
        `我是预言家。我验了${seat}号，是好人。要推他的人，说说依据。`,
    ];
    const start = profile(actor).resolve % openings.length;
    const suffix = suspect ? `今天我更怀疑${suspect}号。` : "先听听其他人的意见。";
    const choices = [...openings.slice(start), ...openings.slice(0, start)].map(line => line + suffix);
    return choices.find(line => !used.has(signature(line))) ?? choices[0];
}

function speak({ kind, me, players, events, phase, pack, rng, version, day }, observed, n) {
    const { checks, votes, claims, suspects, today, mine, recent } = observed;
    const fresh = lines => {
        const available = lines.filter(line => !today.has(signature(line)));
        const unused = available.filter(line => !mine.has(signature(line)));
        return rng.choice(unused.length ? unused : available.length ? available : lines);
    };
    const claimed = claims.has(me.seat);
    const live = new Set(players.filter(p => p.alive).map(p => p.seat));
    const wolf = [...checks.keys()].filter(seat => checks.get(seat) && live.has(seat)).at(-1);
    if (wolf) {
        const lines = [
            `我是预言家，查杀${wolf}号。等会儿看看谁要保他。`,
            `我的验人没变。先出${wolf}号，别分票。`,
            `查杀${wolf}号，这一票出了就知道我说的是真是假。`,
            `记一下，${wolf}号是我验出来的狼，别把这条漏了。`,
        ];
        return fresh(claimed ? lines : lines.slice(0, 1));
    }
    const wait = version >= 3 && day === 1 && !claims.size && me.seat % 3 !== 0 && kind === "TALK" && phase === "DAY_SPEECH";
    if (checks.size && !wait && (kind !== "SHERIFF_CLOSING" || !claimed)) {
        const last = [...checks.keys()].at(-1);
        if (checks.get(last)) return `我验的是${last}号，确实是狼，可惜已经出局了。现在我怀疑${n}号。`;
        if (!claimed || ![...mine].some(line => today.has(line) && line.includes("验了"))) {
            if (version >= 7) return clearance(me.seat, last, checks.has(n) ? null : n, today);
            return `我是预言家，昨晚验了${last}号，是好人。` + (checks.has(n) ? "先听听其他人的意见。" : `今天我更怀疑${n}号。`);
        }
    }
    if (kind === "LAST_WORDS") {
        return fresh([
            `我走了。明天要是还没人问${n}号，我这票就白投了。`,
            `遗言就一句，回头看谁在替${n}号说话。`,
            `我最放不下的是${n}号。明天记得把今天的票翻出来看看。`,
        ]);
    }
    if (kind === "SHERIFF_CLOSING") {
        return fresh([
            `我来归票${n}号。要分票的，明天给个理由。`,
            `听完一圈，我还是想出${n}号。跟不跟这票，你们自己定。`,
        ]);
    }
    if (kind === "BADGE_SPEECH") {
        if (pack.length && !pack.some(seat => claims.has(seat)) && !observed.personality?.plan && rng.random() < 0.55) {
            if (version === 1) return `我跳预言家，昨晚验到${n}号是狼。警徽给我，明晚再验一个。`;
            return `我跳预言家，查杀${n}号。警徽给我，明晚再验一个。`;
        }
        return fresh([
            `我上警是想先定个方向。${n}号，要是有人对跳，你信谁？`,
            `警徽给我，我会把每轮票型记下来。先听${n}号怎么聊。`,
            `我不急着站边，先让有信息的人报查验。${n}号别急着跟票。`,
            `我想拿警徽。要是没人报查验，${n}号，你先说说打算怎么投。`,
        ]);
    }

    const lines = [];
    // The tie announcement and each following PK speech carry this phase.
    if (events.at(-1)?.phase === "DAY_PK_SPEECH") {
        lines.push(
            `平票我就再说一次，我怀疑${n}号。想想谁最巴不得我走。`,
            `再给我留一天吧。先投${n}号，明天我第一个交代。`,
            `刚才投我的人，谁能把理由说清楚？我这轮出${n}号。`,
        );
    }
    if (suspects.has(n) && !pack.length) {
        lines.push(
            `我想先验证查杀，票给${n}号。要是好人，明天就得找预言家算账了。`,
            `${n}号被查杀了。要是你有身份，现在得说了。`,
            `我先信这次查验。今天投${n}号，明天再看是谁在保他。`,
        );
    }
    if (votes.has(n)) {
        const v = votes.get(n);
        lines.push(
            `${n}号上次投了${v}号，理由呢？这轮我先投${n}号。`,
            `我翻了下票，${n}号当时点的是${v}号。你现在还认这票吗？`,
            `先别带偏了，我就想听${n}号聊聊投${v}号的事。`,
        );
    }
    if (recent) {
        const [a, b] = recent;
        if (b === me.seat) {
            lines.push(
                `${a}号，你点我总得有个理由吧？我的票给${n}号。`,
                `我听见${a}号在怀疑我了。我没什么好藏的，先说说${n}号吧。`,
            );
        } else if (b === n) {
            lines.push(
                `我跟${a}号想到一块去了。${n}号，你怎么说？`,
                `${a}号刚才提到的${n}号，也是我想投的人。`,
            );
        } else if (a !== n) {
            lines.push(
                `${a}号想出${b}号，我保留意见。我更怀疑${n}号。`,
                `我先不跟${a}号。比起${b}号，${n}号更值得查。`,
            );
        }
    }
    if (lines.some(line => !today.has(signature(line)))) return fresh(lines);
    return fresh([
        `我想听${n}号说说，谁和谁像是同一边的？`,
        `我先投${n}号。后面谁说服了我，我就改票。`,
        `我怀疑${n}号。别急着跟我，各自报一个名字。`,
        `最难判断的是${n}号，今晚有人能验一下吗？`,
        `先别把身份全交了。我会把票给${n}号，看看还有谁这么想。`,
        `我对${n}号有点不放心，想听听大家怎么说。`,
        `有没有人愿意保${n}号？没有的话我就定了。`,
        `${n}号，你要是坐我这个位置，今天会出谁？`,
        `我的票先压在${n}号这里，等最后再定。`,
        `我只问${n}号一句，今晚你最怕谁出局？`,
        `别让狼跟着混票了。我自己选，投${n}号。`,
        `要我选一个的话，就${n}号吧。说实话还拿不准。`,
    ]);
}
