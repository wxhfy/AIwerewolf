// Browser implementation of the QuickTable replay contract. No mutable match
// state survives a call. parity.py exercises the same command log in Python.
import { profile, council, numbers } from "./roleplay.js";
import { Random } from "./rng.js";
import { chooseMove, digits, report } from "./bot.js";
import { optionsFor } from "./options.js";
import { segments } from "./speech.js";
import { hearingPlan } from "./hearing.js";

const names = "初雪 林深 岚音 北辰 长夏 星野 白露 暮川 青禾 南柯 知秋 云舟".split(" ");
const roles = {
    8: "Werewolf Werewolf Seer Witch Hunter Guard Villager Villager",
    9: "Werewolf Werewolf Werewolf Seer Witch Hunter Villager Villager Villager",
    10: "Werewolf Werewolf WhiteWolfKing Seer Witch Hunter Guard Villager Villager Villager",
    12: "Werewolf Werewolf Werewolf WhiteWolfKing Seer Witch Hunter Guard Idiot Villager Villager Villager",
};
const wolf = p => p.role === "Werewolf" || p.role === "WhiteWolfKing";
const seatOf = p => p.seat;
const button = id => ({ id, type: id, target: null });
const pause = Symbol("waiting for user");

function fail(message) { throw new Error(message); }

function deal({ count, role, mode, seed }) {
    if (!Object.hasOwn(roles, count) || !["play", "watch"].includes(mode)) fail("Invalid table");
    const deck = roles[count].split(" ");
    if (role) {
        if (mode !== "play" || !deck.includes(role)) fail("Invalid role");
        deck.splice(deck.indexOf(role), 1);
    }
    new Random(seed).shuffle(deck);
    if (role) deck.unshift(role);
    return deck.map((role, index) => ({ seat: index + 1, role, alive: true }));
}

// Seat ids are strings in the authoritative tally. In particular, "10" sorts before "2".
function leaders(votes) {
    const counts = new Map();
    for (const { target, weight = 1 } of votes) counts.set(target, (counts.get(target) || 0) + weight);
    const highest = Math.max(...counts.values());
    return [...counts.keys()].filter(seat => counts.get(seat) === highest).sort();
}

class Table {
    #cursor = 0;
    #citation = null;
    #history = [];
    #councilSeed;
    #rng;

    constructor(game) {
        this.players = deal(game);
        this.human = game.mode === "play" ? 1 : null;
        this.version = game.bot_version ?? 2;
        this.#rng = new Random((game.seed ^ 0xcafe) >>> 0);
        this.#councilSeed = (game.seed ^ 0xce12) >>> 0;
        this.moves = game.moves;
        this.prompt = null;
        this.winner = null;
        this.state = {
            phase: "SETUP", day: 0, sheriff: null, revealed: null, previousGuard: null, attacked: null,
            canSave: true, canPoison: true, checks: [], candidates: [], tied: [],
        };
    }

    get alive() { return this.players.filter(p => p.alive); }
    player(seat) { return this.players[seat - 1]; }

    emit(kind, actor = null, target = null, text = "", recipients = null, weight) {
        const { day, phase } = this.state;
        const event = { day, phase, kind, actor, target, text, private: recipients !== null };
        if (kind === "vote") event.weight = weight;
        this.#history.push({ event, recipients });
    }

    visible(seat) {
        return this.#history
            .filter(({ recipients }) => !seat || !recipients || recipients.includes(seat))
            .map(({ event }, index) => ({ seq: index + 1, ...event }));
    }

    select(kind, options) {
        if (this.#cursor === this.moves.length) {
            this.prompt = { kind, phase: this.state.phase, options };
            throw pause;
        }
        const move = this.moves[this.#cursor++];
        const option = options.find(item => item.id === move.option);
        const speech = (move.speech ?? "").trim();
        if (!option || ["talk","press"].includes(option.type) !== Boolean(speech) || [...speech].length > 140) fail("Illegal move");
        return { option, speech };
    }

    ask(kind, player) {
        const options = optionsFor(kind, player, this.players, this.state);
        if (player.seat === this.human) {
            if (this.version >= 3 && kind === "TALK" && this.state.phase === "DAY_SPEECH") {
                return this.discussionTurn(options);
            }
            return this.select(kind, options);
        }
        const move = this.bot(kind, player, options);
        if (kind !== "VOTE" || this.state.tied.length || this.#citation?.challenger !== player.seat) return move;
        const { subject, support } = this.#citation;
        if (move.option.target !== this.human || support < (profile(player.seat).resolve >= 3 ? 2 : 1) ||
            (wolf(player) && wolf(this.player(subject)))) return move;
        const checks = this.visible(player.seat).filter(event => event.kind === "check" && event.actor === player.seat);
        if (checks.some(event => (event.target === this.human && event.text === "狼人") ||
            (event.target === subject && event.text === "好人"))) return move;
        return { ...move, option: options.find(option => option.target === subject) ?? move.option };
    }

    bot(kind, player, options) {
        // The strategy never sees the moderator's roster, seed or hidden night actions.
        const base = chooseMove({
            kind, options, phase: this.state.phase, me: { seat: player.seat, role: player.role }, day: this.state.day,
            players: this.players.map(({ seat, alive }) => ({ seat, alive })),
            pack: wolf(player) ? this.players.filter(wolf).map(seatOf) : [],
            events: this.visible(player.seat), rng: this.#rng, version: this.version, revealed: this.state.revealed,
        });
        if (!this.boundary || !this.edits || options.length < 2 ||
            !["GUARD", "WOLF_TEAM_VOTE", "DIVINE", "WITCH", "VOTE"].includes(kind)) return base;
        const { day, tied, sheriff } = this.state;
        const { seat } = player;
        const entry = { day, seat, base: base.option.id, options: options.map(o => o.id) };
        const round = kind === "VOTE" ? (tied.length ? "pk" : "vote") : "night";
        if (kind === "VOTE") this.ballotChoices.push({ ...entry, round, weight: seat === sheriff ? 1.5 : 1 });
        else this.nightChoices.push(entry);
        const edit = this.edits[this.applied];
        if (edit?.day !== day || (edit.round ?? "night") !== round || edit.seat !== seat) return base;
        const option = options.find(o => o.id === edit.option);
        if (!option || option.id === base.option.id) fail("Invalid replay move");
        this.applied++;
        return { option, speech: "" };
    }

    discussionTurn(options) {
        const ask = this.alive.filter(p => p.seat !== this.human && p.seat !== this.state.revealed)
            .map(({ seat }) => ({ id: "ask:" + seat, type: "ask", target: seat }));
        const press = this.version >= 5 ? ask.map(o => ({ id: "press:" + o.target, type: "press", target: null })) : [];
        const move = this.select("TALK", [...options, ...ask, ...press]);
        const match = /^(\p{Nd}{1,2})\s*号[，,、 ]*你?(?:这轮|今天)?(?:打算|准备|想|会)?(?:投|票给|出)谁[?？。！!]*$/u.exec(this.version >= 5 ? numbers(move.speech) : move.speech);
        const seat = move.option.type === "press" ? Number(move.option.id.split(":")[1]) : move.option.target ?? (match && ask.find(o => o.target === Number(digits(match[1])))?.target);
        if (!seat) return move;
        this.exchange(move, seat, "pledge");
        for (let i = 0; press.length && i < 2; i++) {
            const next = this.select("TALK", [...options, ...press]);
            if (next.option.type === "talk") return next;
            this.exchange(next, Number(next.option.id.split(":")[1]), "retort");
        }
        return this.select("TALK", options);
    }

    exchange(move, seat, kind) {
        this.emit("speech", this.human, null, move.speech || `${seat}号，你今天打算投谁？`);
        if (move.option.type === "press") this.#history.at(-1).event.addressed = seat;
        const candidates = this.alive.filter(p => p.seat !== seat)
            .map(p => ({ id: kind + ":" + p.seat, type: move.option.type === "press" ? "retort" : "pledge", target: p.seat }));
        const answer = this.bot("TALK", this.player(seat), candidates);
        this.emit("speech", seat, null, answer.speech);
        this.#history.at(-1).event[kind] = answer.option.target;
    }

    kill(seat, reason) {
        const player = this.player(seat);
        if (!player.alive) return;
        player.alive = false;
        player.deathDay = this.state.day;
        const reveal = wolf(player) ? "被放逐，属于狼队" : "被放逐，属于好人阵营";
        this.emit("death", null, seat, reason === "vote" ? reveal : "出局");
    }

    aftermath(deaths) {
        for (const [seat, reason] of deaths) {
            const hunter = this.player(seat);
            if (hunter.role !== "Hunter" || reason === "poison") continue;
            this.state.phase = "HUNTER_SHOOT";
            const { target } = this.ask("SHOOT", hunter).option;
            this.kill(target, "hunter");
            this.emit("skill", seat, target, "发动猎人技能");
        }
        const former = this.state.sheriff;
        if (!former || this.player(former).alive) return;
        this.state.phase = "BADGE_TRANSFER";
        const next = this.alive.length ? this.ask("TRANSFER_BADGE", this.player(former)).option.target : null;
        this.state.sheriff = next;
        this.emit("badge", former, next, next ? "移交警徽" : "撕毁警徽");
    }

    consult(player, pack) {
        const kind = "WOLF_TEAM_VOTE";
        const options = optionsFor(kind, player, this.players, this.state);
        const targets = options.map(o => o.target).filter(Boolean);
        const claims = targets.filter(p => this.visible(player.seat).some(e => e.kind === "speech" && e.actor === p &&
            /我[是跳]预言家/.test(report(e.text, this.version))));
        const discuss = (order, actor, target) => council(order, actor, target, pack, claims, (tag, speaker, seat, text) => {
            this.emit("whisper", speaker, seat, text, pack);
            this.#history.at(-1).event.order = tag;
        });
        const rivals = targets.filter(t => t !== this.state.revealed);
        if (player.seat !== this.human) {
            const answer = this.bot(kind, player, options);
            const target = answer.option.target;
            if (target && player.seat === pack[0] && !pack.includes(this.human)) {
                discuss("plot", pack[0], target);
                const others = rivals.filter(p => p !== target);
                // Keep first-night tactics independent of seat order and the action RNG.
                let pair;
                if (this.version >= 7 && this.state.day === 1 && [8, 9].includes(this.players.length)) {
                    if (this.version >= 9) {
                        const plan = new Random(this.#councilSeed);
                        if (plan.random() < 0.55) pair = plan.sample(pack, 2);
                    } else if (profile(pack[0]).resolve >= 2) pair = pack.slice(0, 2);
                }
                if (pair) discuss("gold", ...pair);
                else if (this.state.day === 1 && others.length && profile(pack[1]).counter >= 1)
                    discuss("bluff", pack[1], this.version >= 7 ? this.#rng.choice(others) : others.at(-1));
                else if (this.state.day > 1) discuss("cover", pack[0], pack[0]);
            }
            return answer;
        }
        const action = (type, args) => ({ id: type + ":" + args, type, target: null });
        let proposals = targets.map(t => action("plot", t));
        const allies = pack.slice(1);
        let tactics = allies.flatMap(p => rivals.map(t => action("bluff", p + ":" + t)));
        if (this.version >= 7)
            tactics.push(...allies.flatMap(p => pack.filter(t => t !== p).map(t => action("gold", p + ":" + t))));
        tactics.push(...pack.filter(p => allies.some(ally => ally !== p)).map(p => action("cover", p)));
        for (;;) {
            const move = this.select(kind, [...options, ...proposals, ...tactics]);
            const order = move.option.type;
            if (!["plot", "bluff", "cover", "gold"].includes(order)) return move;
            const args = move.option.id.split(":").slice(1).map(Number);
            discuss(order, ["bluff", "gold"].includes(order) ? args[0] : player.seat, args.at(-1));
            if (order === "plot") proposals = [];
            else tactics = [];
        }
    }

    night() {
        const state = this.state;
        if (state.day && !this.boundary) this.select("CONTINUE", [button("next")]);
        state.day++;
        state.tied = [];
        state.attacked = null;
        state.phase = "NIGHT_START";
        this.emit("night");
        const guard = this.alive.find(p => p.role === "Guard");
        let protectedSeat = null;
        if (guard) {
            state.phase = "NIGHT_GUARD_ACTION";
            protectedSeat = this.ask("GUARD", guard).option.target;
            state.previousGuard = protectedSeat;
            this.emit("skill", guard.seat, protectedSeat, "守护", [guard.seat]);
        }
        state.phase = "NIGHT_WOLF_ACTION";
        const wolves = this.alive.filter(wolf);
        const pack = wolves.map(seatOf);
        const attacks = wolves.map(p => {
            const { target } = (this.version >= 5 && pack.length > 1
                ? this.consult(p, pack) : this.ask("WOLF_TEAM_VOTE", p)).option;
            this.emit("skill", p.seat, target, "提议夜袭", pack);
            return { target };
        });
        const [attacked] = leaders(attacks);
        state.attacked = attacked;
        if (this.boundary && this.edits) this.attacks[state.day] = attacked;
        this.emit("skill", null, attacked, "狼队决定夜袭", pack);
        const seer = this.alive.find(p => p.role === "Seer");
        if (seer) {
            state.phase = "NIGHT_SEER_ACTION";
            const { target } = this.ask("DIVINE", seer).option;
            state.checks.push(target);
            this.emit("check", seer.seat, target, wolf(this.player(target)) ? "狼人" : "好人", [seer.seat]);
        }
        const witch = this.alive.find(p => p.role === "Witch");
        let saved = false, poisoned = null;
        if (witch) {
            state.phase = "NIGHT_WITCH_ACTION";
            const { type, target } = this.ask("WITCH", witch).option;
            saved = type === "witch_save";
            if (saved) state.canSave = false;
            if (type === "witch_poison") {
                state.canPoison = false;
                poisoned = target;
            }
            const text = saved ? "使用解药救下" : poisoned ? "使用毒药" : "保留药剂";
            this.emit("skill", witch.seat, target, text, [witch.seat]);
        }
        state.phase = "NIGHT_RESOLVE";
        const deaths = new Map();
        // Guarding and saving the same victim cancel each other.
        if ((protectedSeat === attacked) === saved) deaths.set(attacked, "attack");
        if (poisoned && !deaths.has(poisoned)) deaths.set(poisoned, "poison");
        for (const [seat, reason] of deaths) this.kill(seat, reason);
        if (!deaths.size) this.emit("news", null, null, "昨夜是平安夜");
        this.aftermath(deaths);
        state.phase = "NIGHT_RESOLVE";
    }

    speak(player, kind) {
        const { speech } = this.ask(kind, player);
        for (const text of segments(speech)) this.emit("speech", player.seat, null, text);
        if (player.role !== "WhiteWolfKing" || !["TALK", "BADGE_SPEECH"].includes(kind)) return false;
        const { type, target } = this.ask("BOOM", player).option;
        if (type !== "boom") return false;
        this.state.phase = "WHITE_WOLF_KING_BOOM";
        this.kill(player.seat, "boom");
        this.kill(target, "boom");
        this.emit("skill", player.seat, target, "自爆带走");
        this.aftermath([[target, "boom"]]);
        return true;
    }

    // All voters see the same prior history. Publish only after the last vote.
    poll(voters, election) {
        const label = election ? "选警长" : this.state.tied.length ? "加赛" : "放逐";
        const votes = voters.map(p => ({
            actor: p.seat,
            target: this.ask(election ? "BADGE_ELECTION" : "VOTE", p).option.target,
            weight: !election && p.seat === this.state.sheriff ? 1.5 : 1,
        }));
        // Both arms consume exactly the original decisions and RNG up to this ballot.
        const fork = this.fork;
        if (fork && !this.boundary && fork.vote.day === this.state.day && fork.vote.text === label) {
            const edited = votes.find(v => v.actor === fork.vote.actor);
            if (!edited || edited.target !== fork.vote.target ||
                !optionsFor("VOTE", this.player(edited.actor), this.players, this.state).some(o => o.target === fork.target)) {
                fail("Invalid ballot");
            }
            edited.target = fork.target;
            this.boundary = this.visible(this.human).length + votes.length;
            this.human = this.#citation = null;
        }
        for (const { actor, target, weight } of votes) this.emit("vote", actor, target, label, null, weight);
        return leaders(votes);
    }

    election() {
        const state = this.state;
        state.phase = "DAY_BADGE_SIGNUP";
        const bots = this.alive.filter(p => p.seat !== this.human);
        state.candidates = this.#rng.sample(bots.map(seatOf), Math.min(bots.length, this.human ? 2 : 3));
        if (this.human && this.player(this.human).alive) {
            if (this.select("SIGNUP", [button("stay"), button("join")]).option.id === "join") {
                state.candidates.push(this.human);
            }
        }
        state.phase = "DAY_BADGE_SPEECH";
        for (const player of this.alive) {
            if (state.candidates.includes(player.seat) && this.speak(player, "BADGE_SPEECH")) return true;
        }
        state.phase = "DAY_BADGE_ELECTION";
        const voters = this.alive.filter(p => !state.candidates.includes(p.seat));
        [state.sheriff] = this.poll(voters.length ? voters : this.alive, true);
        this.emit("badge", null, state.sheriff, "当选警长");
        state.candidates = [];
        return false;
    }

    discussion() {
        const state = this.state;
        state.phase = "DAY_SPEECH";
        const living = this.alive;
        const recent = this.players.filter(p => p.deathDay >= state.day - 1)
            .sort((a, b) => a.deathDay - b.deathDay || a.seat - b.seat);
        const anchor = state.day === 1 ? state.sheriff : recent.at(-1)?.seat;
        const first = Math.max(0, living.findIndex(p => p.seat > anchor));
        for (const player of [...living.slice(first), ...living.slice(0, first)]) {
            if (this.speak(player, "TALK")) return true;
        }
        if (state.sheriff) {
            state.phase = "DAY_SHERIFF_CLOSING";
            this.speak(this.player(state.sheriff), "SHERIFF_CLOSING");
        }
        return false;
    }

    hearing(voters) {
        this.#citation = null;
        const plan = hearingPlan(this.visible(this.human), this.state.day, this.human,
            new Set(voters.map(seatOf)), new Set(this.alive.map(seatOf)), this.version);
        if (!plan) return;
        const line = (actor, hearing, text, data) => {
            this.emit("speech", actor, null, text);
            Object.assign(this.#history.at(-1).event, { hearing, ...data });
        };
        const { challenger, evidence } = plan;
        line(challenger, "question", "1号，我还是怀疑你。还有哪句原话，你希望大家开票前再听一次？", { addressed: this.human });
        const options = evidence.map(({ seq, subject }) => ({ id: "cite:" + seq, type: "cite", target: null, evidence: { seq, subject } }));
        const { option } = this.select("HEARING", [...options, button("pass")]);
        if (option.type !== "cite") return;
        const { seq, subject } = option.evidence;
        this.#citation = { challenger, subject, support: evidence.find(item => item.seq === seq).support };
        line(this.human, "cite", "请回听这句原话，再决定你那一票。", { reference: seq });
        line(challenger, "reply", "好，话先记下。等大家都交票了再看。");
    }

    exile() {
        const state = this.state;
        state.phase = "DAY_VOTE";
        const voters = this.alive.filter(p => p.seat !== state.revealed && !state.tied.includes(p.seat));
        if (this.version >= 6 && this.human && !state.tied.length) this.hearing(voters);
        const top = this.poll(voters, false);
        state.phase = "DAY_RESOLVE";
        if (!top.length) return;
        if (top.length > 1) {
            if (state.tied.length) {
                this.emit("news", null, null, "再次平票，今天无人出局");
                return;
            }
            state.tied = top;
            state.phase = "DAY_PK_SPEECH";
            this.emit("news", null, null, "票数相同，进入加赛发言");
            for (const player of this.alive) {
                if (top.includes(player.seat) && this.speak(player, "TALK")) return;
            }
            return this.exile();
        }
        const [seat] = top;
        const target = this.player(seat);
        if (target.role === "Idiot" && !state.revealed) {
            state.revealed = seat;
            this.emit("reveal", null, seat, "白痴翻牌，失去投票权");
            return;
        }
        this.emit("news", null, seat, "得票最高，请留遗言");
        state.phase = "DAY_LAST_WORDS";
        this.speak(target, "LAST_WORDS");
        this.kill(seat, "vote");
        if (this.finished()) return;
        state.tied = [];
        this.aftermath([[seat, "vote"]]);
        state.phase = "DAY_RESOLVE";
    }

    finish(reason) {
        this.winner = reason === "all_wolves_dead" ? "village" : "wolf";
        this.emit("end", null, null, reason);
        return true;
    }

    finished() {
        if (this.winner) return true;
        const living = this.alive;
        const good = living.filter(p => !wolf(p));
        if (good.length === living.length) return this.finish("all_wolves_dead");
        if (living.length >= 2 * good.length) return this.finish("wolves_reached_parity");
        if (good.every(p => p.role === "Villager")) return this.finish("all_gods_dead");
        if (!good.some(p => p.role === "Villager")) return this.finish("all_villagers_dead");
        return false;
    }

    run() {
        while (!this.winner) {
            this.night();
            if (this.finished()) return;
            if (this.state.day >= 10) return this.finish("max_days_reached");
            this.state.phase = "DAY_START";
            this.emit("day");
            const interrupted = this.state.day === 1 && this.election();
            if (!interrupted && !this.discussion()) this.exile();
            if (this.finished()) return;
        }
    }

    snapshot() {
        if (this.#cursor !== this.moves.length) fail("Unexpected move after game end");
        const players = this.players.map(p => {
            const known = !this.human || p.seat === this.human || (wolf(this.player(this.human)) && wolf(p));
            const name = p.seat === this.human ? "你" : names[p.seat - 1];
            const voice = this.version >= 5 && p.seat !== this.human && profile(p.seat);
            return { seat: p.seat, name, ...(known || this.winner ? { known, role: p.role } : {}),
                ...(voice ? { style: voice.style, habit: voice.habit } : {}) };
        });
        return {
            players, model_opponent: null, human: this.human, prompt: this.prompt, revision: this.#cursor,
            winner: this.winner, events: this.visible(this.human),
        };
    }
}

export function playTurn(game) {
    const table = new Table(game);
    try {
        table.run();
    } catch (err) {
        if (err !== pause) throw err;
    }
    return table.snapshot();
}

export function compareBranches(game, table, seq, target, plan) {
    const vote = table.events[seq - 1];
    if (!table.winner || vote?.kind !== "vote" || vote.phase !== "DAY_VOTE" ||
        !["放逐", "加赛"].includes(vote.text) || vote.target === target) fail("Invalid edit");

    const point = plan?.explore;
    if (plan) {
        let last = 3 * vote.day + (vote.text === "加赛" ? 2 : 1);
        if (!["control", "changed"].includes(plan.path)) fail("Invalid path");
        for (const edit of point ? [...plan.edits, point] : plan.edits) {
            const stage = ["night", "vote", "pk"].indexOf(edit.round ?? "night");
            const next = 3 * edit.day + stage;
            if (stage < 0 || next <= last) fail("Expected one change per later round");
            last = next;
        }
    }
    function simulate(choice, path, edits = plan?.edits) {
        const branch = new Table(game);
        const viewer = branch.human;
        branch.fork = { vote, target: choice };
        if (plan?.path === path) {
            branch.edits = edits;
            branch.applied = 0;
            branch.nightChoices = [];
            branch.ballotChoices = [];
            branch.attacks = {};
        }
        branch.run();
        const events = branch.visible(viewer);
        const expected = table.events.slice(0, branch.boundary);
        expected[seq - 1] = { ...vote, target: choice };
        if (!branch.boundary || !branch.winner ||
            JSON.stringify(events.slice(0, branch.boundary)) !== JSON.stringify(expected)) fail("Replay mismatch");
        if (branch.edits && branch.applied !== branch.edits.length) fail("Move not reached");
        return {
            ...(branch.edits ? {
                night_choices: branch.nightChoices, ballot_choices: branch.ballotChoices, attacks: branch.attacks,
            } : {}),
            winner: branch.winner,
            events: events.slice(branch.boundary).filter(e => !e.private).map((e, i) => ({ ...e, seq: i + 1 })),
        };
    }
    const pair = { control: simulate(vote.target, "control"), changed: simulate(target, "changed") };
    if (point) {
        const arm = pair[plan.path];
        const pick = [...arm.night_choices, ...arm.ballot_choices].find(c =>
            c.day === point.day && c.seat === point.seat && (c.round ?? "night") === (point.round ?? "night"));
        if (!pick) fail("Move not reached");
        arm.alternatives = pick.options.filter(o => o !== pick.base).map(option => {
            const { winner, events, attacks } = simulate(plan.path === "control" ? vote.target : target,
                plan.path, [...plan.edits, { ...point, option }]);
            return { option, winner, attacks, events: events.filter(e =>
                ["day", "night", "death", "news", "reveal", "badge", "end"].includes(e.kind)) };
        });
    }
    return pair;
}
