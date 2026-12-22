// Mirror table_roleplay.py. All memory is reconstructed from the seat's own view.
import { numbers } from "../../lib/publicReport.mjs";
export { numbers };
import profiles from "../../../backend/domains/werewolf/table_roleplay.json" with { type: "json" };

export const profile = (seat) => profiles[seat - 1];
const suggest =
    /(?:^|[，,。；！!？?\s])(?:那|不如|要不|请|咱们|你|我们|我|一起|今天|这轮|跟我|能不能|建议|先|就|去)*(?:改投|改票给|改成|改出|投|出|换成|怀疑|质疑|票给|查杀)\s*(\d{1,2})\s*号/;

export function council(order, actor, target, pack, claims, say) {
    if (order === "plot") {
        say(order, actor, target, `今晚先考虑${target}号。你们怎么想？`);
        pack.filter((p) => p !== actor).forEach((ally, i) => {
            const rival = claims.find((p) => p !== target);
            const reply = (text) => say("intent", ally, target, text);
            if (rival && !claims.includes(target) && profile(ally).resolve >= 2)
                say("intent", ally, rival, `我不同意。${rival}号跳过预言家，再给他一晚太危险。`);
            else if (claims.includes(target)) reply(`同意，${target}号跳过预言家。别让他再报验人。`);
            else if (!i) reply(`行，我跟${target}号。天亮要是没人出局，先别急着聊他。`);
            else if (i === 1) reply(`那就定${target}号。白天咱俩别一上来就互相认好。`);
            else reply(`我也选${target}号。明天我会盯着谁先提用药。`);
        });
    } else if (order === "gold") {
        say("assign", pack.find(p => p !== actor), target, `明天请${actor}号跳预言家，给${target}号发金水。`);
        say(order, actor, target, `我来报。${target}号别急着认我，咱俩绑得太紧，翻一张就全露了。`);
    } else if (order === "bluff") {
        say("assign", pack[0], target, `请${actor}号明天跳预言家，给${target}号发查杀。`);
        say(order, actor, target, `我来跳。要是${target}号没活到白天，我就不报了。`);
    } else {
        const defender = pack.find((p) => p !== target && p !== actor);
        say("assign", actor, target, `明天帮${target}号说句话，别让他成了焦点。`);
        say(order, defender, target, `我来保${target}号。你们别跟着一起保，太显眼。`);
    }
}

export class Temperament {
    constructor({ me, day, events }) {
        this.me = me.seat;
        this.voice = profile(me.seat);
        this.day = day;
        this.grievance = new Map();
        this.calls = new Map();
        this.previous = "";
        this.campaignChecks = [];
        for (const event of events) {
            const { kind, actor, target, order, text } = event;
            if (kind === "vote" && event.phase === "DAY_VOTE" && target === this.me)
                this.grievance.set(actor, [event.day, "投了我"]);
            if (event.day !== day) continue;
            if (kind === "whisper") {
                if (order === "bluff" || order === "cover" || order === "gold") this.plan = event;
                if (order === "intent" && actor === this.me) this.intent = target;
            } else if (kind === "speech") {
                this.question = numbers(text);
                if (actor === this.me && event.phase === "DAY_BADGE_SPEECH") this.campaignChecks.push(this.question);
                const call = event.pledge || event.retort;
                if (!call) continue;
                this.last = actor;
                this.calls.set(actor, call);
                if (actor === this.me) {
                    this.position = call;
                    this.previous = this.question;
                }
            }
        }
    }
    remember(actor, accused, day) {
        if (accused === this.me && (this.grievance.get(actor)?.[0] ?? -1) < day)
            this.grievance.set(actor, [day, "点过我"]);
    }
    bias(pid, { pressure, pointed, broken, shield, exposed }) {
        const { voice, me } = this;
        let value = Math.min(pressure[pid] ?? 0, 3) * voice.follow;
        if (this.grievance.get(pid)?.[0] < this.day) value += voice.grudge;
        if (pointed.get(pid) === me) value += voice.counter - (me % 3 === 0 ? 1.8 : 0.6);
        if (["查账", "谨慎"].includes(voice.style) && broken.has(pid)) value += 3;
        if (voice.style === "护短") {
            if (shield.has(pid)) value -= 2;
            if (exposed.has(pid)) value += 3;
        }
        if (this.plan?.order === "bluff" && this.plan.target === pid) value += 3;
        return value;
    }
    speak(
        n,
        others,
        pack,
        { stated, accusers, claims, broken, refuted, exposed, pointed, votes, suspects, shield, recent },
    ) {
        const { plan, me, voice } = this;
        if (plan && plan.actor === me && others.includes(plan.target)) {
            const seat = plan.target;
            if (plan.order === "bluff" && !pack.some((p) => claims.has(p)))
                return `我跳预言家，查杀${seat}号。今天我投${seat}号，敢保他的也说句话。`;
            if (plan.order === "cover") return `我保${seat}号。真想推他，先把依据说清楚。我更怀疑${n}号。`;
        }
        const original = stated.get(this.day + ":" + me);
        if (this.position && original && original !== this.position && this.position === n)
            return `刚才我从${original}号改到了${n}号。谁觉得我在躲票，就冲我问。`;
        if (this.position && !original && n === this.position)
            return `前面让我评理，我说的是${n}号。现在我还是这个判断。`;
        if (broken.has(n) || refuted.has(n) || exposed.has(n) || this.position || accusers.get(me)?.has(n)) return;
        if (voice.grudge >= 2 && this.grievance.has(n)) {
            const [day, verb] = this.grievance.get(n);
            if (day < this.day) return `${n}号，第${day}天你${verb}。这笔账我还记着。今天我投${n}号。`;
        }
        if (voice.counter >= 2 && pointed.get(n) === me)
            return `${n}号，点我可以，别躲。我投${n}号。你敢跟我上加赛吗？`;
        if (!votes.has(n) && !suspects.has(n) && !shield.has(n) && !shield.has(me) && recent?.[1] !== me)
            return voice.opening.replaceAll("{n}", n);
    }
    retort(target, others, observed, pack, revealed, version, normalizeDigits) {
        const { checks, votes, stated, broken, claims, pointed, shield, suspects, refuted, exposed, spoken, accusers } =
            observed;
        const { question: q, me, voice, calls, last } = this;
        const named = [...q.matchAll(/(?<!\d)(\d{1,2})\s*号/g)].map((m) => Number(m[1]));
        const n = this.position || target;
        const subject = named.find((p) => p !== me) ?? (last !== me ? last : undefined);
        const focus = subject ?? n;
        if (version >= 6 && accusers.get(focus)?.has(me) && /竞选|警上|上警|警长发言/.test(q) &&
            /突然|晚报|没报|不报|才报|为什么|何时|什么时候/.test(q) && /验|查杀/.test(q)) {
            const recorded = this.campaignChecks.some(text =>
                [...normalizeDigits(text).matchAll(/(?:查杀|查验|验了|验过)\s*(\d{1,2})\s*号/g)]
                    .some(([, seat]) => Number(seat) === focus));
            if (recorded) return [n, `我在警上就报过${focus}号，翻竞选记录就能核对。`];
            return [n, `我警上没报${focus}号的查验，白天才亮出来。你可以质疑我晚报，但我现在还认这张查杀。`];
        }
        if (version >= 10 && named.length && /如果|万一|要是|假如/.test(q)) {
            const who = named[0];
            if (accusers.get(who)?.has(me) && /好人|翻好|好牌|白牌/.test(q))
                return [n, `${who}号的查杀是我报的。真翻了好人，明天就拿我开刀。你敢先把今天这票亮出来吗？`];
            if (observed.witnesses.get(who)?.has(me) && /翻(?:了|出|成|的)?狼|是狼/.test(q))
                return [n, `${who}号的金水是我发的。他要是翻狼，你先来找我。可你怀疑他，总得说说哪句话有问题吧？`];
        }
        const rival = Number(suggest.exec(q)?.[1]);
        const explicit = checks.get(n) || refuted.has(n) || accusers.get(me)?.has(n);
        const author = (seat) => Math.min(...[...(accusers.get(seat) ?? [])].filter((a) => !refuted.has(a)));
        const evidence = (seat) => {
            if (checks.get(seat)) return `我是预言家，查杀${seat}号。还要我怎么证明？`;
            if (refuted.has(seat)) return `${seat}号报的查杀是${refuted.get(seat)}号，结果翻了好人。`;
            if (exposed.has(seat)) return `${seat}号保过的${exposed.get(seat)}号翻狼了。`;
            if (broken.has(seat)) {
                const [before, after] = broken.get(seat);
                return `${seat}号说投${before}号，却投了${after}号。`;
            }
            if (suspects.has(seat)) return `${author(seat)}号给${seat}号发了查杀。你更信谁？`;
            if (this.grievance.has(seat)) {
                const [day, verb] = this.grievance.get(seat);
                return `第${day}天${seat}号${verb}。我想听他的理由，你替他答吗？`;
            }
            if (votes.has(seat)) return `${seat}号上次投了${votes.get(seat)}号。你能解释那票吗？`;
            if (pointed.has(seat)) return `${seat}号点了${pointed.get(seat)}号。我想让他们两个当面聊。`;
            if (!spoken.has(seat)) return `${seat}号今天还没开口。我在试他的反应，没说他一定是狼。`;
            return `我拿不出${seat}号是狼的铁证。要是换你，你会投谁？`;
        };
        const quote = /(?:说|报|承诺|答应)(?:过|好|的|要|是|想|会|今天|这轮|投|出|票给|给)*\s*(\d{1,2})\s*号/.exec(q);
        const first = stated.get(this.day + ":" + me);
        if (quote && this.position && first) {
            const cited = Number(quote[1]);
            const prefix = [first, n].includes(cited) ? "" : `我最先报的可不是${cited}号。`;
            if (first !== n) return [n, `${prefix}我先报的${first}号，后来改投${n}号。这一票我自己解释。`];
            return [n, `${prefix}我当面报的是${n}号，现在没变。`];
        }
        if (named.length >= 2 && /更信|信谁|更像|二选一|选谁|站谁|谁是狼/.test(q)) {
            const [a, b] = named;
            if (me === a || me === b)
                return [n, `${a}号和${b}号里有我，你让我怎么选？让${a === me ? b : a}号先报票，我再跟他对。`];
            if (claims.has(a) && claims.has(b) && accusers.get(b)?.has(a) && accusers.get(a)?.has(b))
                return [n, `${a}号和${b}号互发查杀，至少有一个说谎。先让两人报下一晚验谁，明天核对。`];
            if (n === a || n === b) return [n, `${a}号和${b}号里我更怀疑${n}号。` + evidence(n)];
            return [n, `为什么只在${a}号和${b}号里选？你先告诉我怎么排除${n}号。`];
        }
        if (/如果|万一|要是|假如/.test(q) && /好人|翻好|好牌|白牌/.test(q)) {
            const who = named[0] ?? n;
            if (author(who) < Infinity)
                return [n, `要是${who}号翻好人，我会回头找报查杀的${author(who)}号。你敢也留个判断吗？`];
            if (who !== n) return [n, `就算${who}号翻了好人，也不能证明${n}号没问题。你觉得这两人有什么联系？`];
        }
        if (!Number.isNaN(rival) && rival !== n) {
            if (rival === me) return [n, `要我投自己？你先说说，为什么替${n}号解围？`];
            if (!others.includes(rival) || rival === revealed)
                return [n, `${rival}号不合适。还是说回${n}号，你替他解释得了吗？`];
            const strong = refuted.has(rival) || exposed.has(rival) || broken.has(rival) || suspects.has(rival);
            if (
                !explicit &&
                !pack.includes(rival) &&
                checks.get(rival) !== false &&
                (strong || (voice.resolve < 2 && !suspects.has(n)))
            ) {
                const reason = strong ? evidence(rival) : "这票我本来就没把握。";
                return [rival, `${reason}${n}号先放一放，我改投${rival}号。你会跟吗？`];
            }
            return [n, `你让我改投${rival}号，可${n}号的事还没说清。` + evidence(n)];
        }
        if (/改口|改票|变卦/.test(q) && first && this.position && !/昨天|上轮|上次/.test(q)) {
            if (first !== n) return [n, `没错，我先报的${first}号，刚才改投了${n}号。我愿意为这票负责。`];
            return [n, `你再听一次，我报的${n}号，没改过口。`];
        }
        if (/改票|改口|变卦|说好|反悔|昨天|上轮|上次|票型|投了|票投|投过/.test(q)) {
            const who = subject && named.length && !q.includes("你") ? subject : me;
            if (broken.has(who)) {
                const [before, after] = broken.get(who);
                return [n, `${who}号确实说投${before}号，开票是${after}号。这两张票不能混为一谈。今天我看${n}号。`];
            }
            if (votes.has(who))
                return [n, `翻记录，${who}号上次投的是${votes.get(who)}号。今天我看${n}号。你觉得哪一票有问题？`];
            const original = stated.get(this.day + ":" + me);
            if (this.position && original && original !== n)
                return [n, `我开始报的是${original}号，刚才改了。现在我看${n}号。`];
            return [n, `还没有${who}号的放逐票，别把口头表态当成开票。我现在看${n}号。`];
        }
        if (/同意|站边|怎么看|认同|赞成|跟谁|信.{0,4}号|评理|说得对|跟他|跟她/.test(q) && subject) {
            const call = calls.get(subject) || pointed.get(subject);
            if (call) {
                if (call === n) return [n, `${subject}号和我都盯着${n}号。方向一样，不代表我信他。你怎么想？`];
                return [n, `我不跟${subject}号。他点的是${call}号，我更怀疑${n}号。` + evidence(n)];
            }
            return [n, `我还没听见${subject}号明确点谁。先让他给个名字，再看是不是也盯着${n}号。`];
        }
        if (/查杀|查验|预言家|金水|验了|验人|对跳/.test(q)) {
            if (checks.get(n)) return [n, `我是预言家，查杀${n}号。我可以拿自己这张牌担保。你敢和我一起投吗？`];
            if (refuted.has(focus)) return [n, evidence(focus) + `今天我看${n}号。`];
            if (author(focus) < Infinity)
                return [n, `给${focus}号报查杀的是${author(focus)}号。先验这句话，别把跳身份当成了证据。我看${n}号。`];
            if (claims.has(focus)) return [n, `${focus}号是跳过预言家，可谁能替他证明？我还是想先听${n}号。`];
            return [n, `我没听到能坐实${focus}号身份的查验。你要我信谁？这票我先留在${n}号。`];
        }
        if (/保|掩护|同伙|队友|一伙|包庇|站台|捞人/.test(q)) {
            const ally = shield.get(focus);
            if (ally) return [n, `刚才是${ally}号保了${focus}号。把他俩的票放一起看，别急着认成一伙。我看${n}号。`];
            return [n, `我没听到有人明确保${focus}号。你说的是哪句话？我现在看${n}号。`];
        }
        if (
            /不投|别投|不要投|不出|先放|不跟|凭什么|为什么|理由|证据|依据|逻辑|如果|万一|要是|反对|解释|质疑|怀疑|甩锅/.test(
                q,
            )
        ) {
            const clue = evidence(n);
            if (rival === n) return [n, `你也点${n}号？那你先说自己的依据，咱俩对一遍。`];
            if (this.previous.includes(clue) || /如果|万一|要是/.test(q)) {
                if (version >= 10 && accusers.get(n)?.has(me) && !refuted.has(me))
                    return [n, `${n}号的查杀是我报的。这话我不收回，你准备投谁？`];
                if (author(n) < Infinity)
                    return [n, `要是${n}号翻好人，我会回头找报查杀的${author(n)}号。你敢也留个判断吗？`];
                return [n, `要是${n}号翻好人，明天先追我这票。可你光反问我，自己准备投谁？`];
            }
            return [n, voice.doubt + clue];
        }
        if (/投谁|出谁|投哪|站哪|打算投|怀疑谁|投给谁|票给谁|票给哪/.test(q))
            return [n, evidence(n) + (calls.size ? `我投${n}号。` : "")];
        if (subject && subject !== n) return [n, `你提到${subject}号，想让我拿他和${n}号比什么，票还是发言？`];
        return [n, `你问的是我为什么点${n}号，还是要我换人？给个具体的座号或票型吧。`];
    }
}
