// Replay counterpart of backend/domains/werewolf/table_bot.py. The bot only
// consumes this seat's projected events, public roster and legal options.
const stance = /(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?(?:我(?:的|来|先|更|还是|也|会把)?|先)?(怀疑|质疑|查杀|票给|投|出|归票|想出|票先压在)\s*(\d{1,2})\s*号/g;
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

function observe({ events, day, me, players, version }) {
    const legacy = version === 1;
    const seats = new Set(players.map(p => p.seat));
    const checks = new Map(), votes = new Map();
    const claims = new Set(), cleared = new Set(), suspects = new Set();
    const pressure = [], evidence = [];
    const today = new Set(), mine = new Set();
    let recent, promised;

    for (const event of events) {
        const { actor, target, phase, kind } = event;
        if (kind === "check" && actor === me.seat) checks.set(target, event.text === "狼人");
        if (kind === "vote" && phase === "DAY_VOTE") votes.set(actor, target);
        if (kind === "death" && event.text.startsWith("被放逐，属于")) {
            const wolf = event.text === "被放逐，属于狼队";
            for (const [voter, candidate] of votes) {
                const weight = target === candidate ? (wolf ? -2.5 : 0.55) : (wolf ? 1.5 : 0);
                evidence[voter] = (evidence[voter] ?? 0) + weight;
            }
        }
        if (kind !== "speech") continue;
        const text = event.text.replace(/\p{Nd}/gu, decimalDigit);
        const current = event.day === day;
        const key = signature(text);
        if (current) today.add(key);
        if (actor === me.seat) mine.add(key);
        const seer = text.includes("我是预言家") || text.includes("我跳预言家");
        if (seer) {
            claims.add(actor);
            const good = legacy ? /验了(\d+)号，是好人/g : /验了\s*(\d{1,2})\s*号[，,]\s*是好人/g;
            for (const [, seat] of text.matchAll(good)) cleared.add(Number(seat));
            if (legacy) for (const [, seat] of text.matchAll(/查杀(\d+)号/g)) suspects.add(Number(seat));
        }
        for (const match of text.matchAll(legacy ? legacyStance : stance)) {
            const accused = Number(match.at(-1));
            if (!seats.has(accused) || actor === accused) continue;
            const verb = match[1];
            pressure[accused] = (pressure[accused] ?? 0) + (current ? 1 : 0.3);
            if (legacy ? text.includes("查杀") : verb === "查杀") {
                pressure[accused] += 1.6;
                if (seer && !legacy) suspects.add(accused);
            }
            if (!current) continue;
            if (actor !== me.seat) recent = [actor, accused];
            else if (!legacy && !["怀疑", "质疑", "查杀"].includes(verb) && commitment.has(phase)) promised = accused;
        }
    }
    return { checks, votes, claims, cleared, suspects, pressure, evidence, today, mine, recent, promised };
}

export function chooseMove(view) {
    const { kind, options, me, players, pack, rng, version, day } = view;
    if (!options.length) throw new RangeError("No legal bot action");
    const observed = observe(view);
    const { pressure, checks, votes, claims, evidence, suspects, cleared, promised } = observed;
    const revealed = version === 1 ? null : view.revealed;
    const others = players.filter(p => p.alive && p.seat !== me.seat).map(p => p.seat);
    const talk = options[0].type === "talk";
    const scores = [];
    for (const seat of others) {
        // Both draws always happen, even for zero pressure and revealed seats.
        let value = rng.random() * 2.5 + Math.min(pressure[seat] ?? 0, 3) * rng.uniform(0.25, 1.25);
        if (!pack.length) {
            value += evidence[seat] ?? 0;
            if (suspects.has(seat)) value += 6;
            if (cleared.has(seat) || claims.has(seat)) value -= 3.5;
        }
        if (checks.has(seat)) value += checks.get(seat) ? 20 : -10;
        if (pack.includes(seat)) value -= 8;
        if (votes.get(seat) === me.seat) value += 0.8;
        if (claims.has(seat) && me.role === "Seer") value += 10;
        scores[seat] = seat === revealed && (!pack.length || kind === "VOTE" || talk) ? -Infinity : value;
    }
    if (talk) {
        const target = others.length ? highest(others, seat => scores[seat]) : me.seat;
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
        if (rng.random() < 0.55) targets = prefer(targets, o => claims.has(o.target));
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
        const trusted = pack.length ? new Set(pack) : confirmed.size ? confirmed : claims;
        return move(rng.choice(prefer(targets, o => trusted.has(o.target))));
    }
    return move(highest(targets, o => scores[o.target] ?? 0));
}

function speak({ kind, me, players, events, pack, rng, version }, observed, n) {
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
    if (checks.size && (kind !== "SHERIFF_CLOSING" || !claimed)) {
        const last = [...checks.keys()].at(-1);
        if (checks.get(last)) return `我验的是${last}号，确实是狼，可惜已经出局了。现在我怀疑${n}号。`;
        if (!claimed || ![...mine].some(line => today.has(line) && line.includes("验了"))) {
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
        if (pack.length && !pack.some(seat => claims.has(seat)) && rng.random() < 0.55) {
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
