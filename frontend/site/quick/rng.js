// QuickTable seeds are uint32. Match CPython random.Random's integer seeding,
// 53-bit floats and rejection sampling so existing replays keep their deals.
export class Random {
    constructor(seed) {
        if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) throw new RangeError("Invalid seed");
        const state = this.state = new Uint32Array(624);
        this.index = 624;
        state[0] = 19650218;
        const mix = (x, m) => Math.imul(x ^ (x >>> 30), m);
        for (let i = 1; i < 624; i++) state[i] = mix(state[i - 1], 1812433253) + i;
        let i = 1;
        for (let n = 0; n < 624 + 623; n++) {
            const adding = n < 624;
            state[i] = (state[i] ^ mix(state[i - 1], adding ? 1664525 : 1566083941)) + (adding ? seed : -i);
            if (++i === 624) {
                state[0] = state[623];
                i = 1;
            }
        }
        state[0] = 0x80000000;
    }

    word() {
        const state = this.state;
        if (this.index === 624) {
            for (let i = 0; i < 624; i++) {
                const pair = (state[i] & 0x80000000) | (state[(i + 1) % 624] & 0x7fffffff);
                state[i] = state[(i + 397) % 624] ^ (pair >>> 1) ^ ((pair & 1) ? 0x9908b0df : 0);
            }
            this.index = 0;
        }
        let value = state[this.index++];
        value ^= value >>> 11;
        value ^= (value << 7) & 0x9d2c5680;
        value ^= (value << 15) & 0xefc60000;
        return (value ^ (value >>> 18)) >>> 0;
    }

    random() {
        return ((this.word() >>> 5) * 67108864 + (this.word() >>> 6)) / 9007199254740992;
    }

    uniform(a, b) {
        return a + (b - a) * this.random();
    }

    below(n) {
        if (!n) throw new RangeError("Empty choice");
        let value;
        do value = this.word() >>> Math.clz32(n); while (value >= n);
        return value;
    }

    choice(items) {
        return items[this.below(items.length)];
    }

    shuffle(items) {
        for (let i = items.length - 1; i > 0; i--) {
            const j = this.below(i + 1);
            [items[i], items[j]] = [items[j], items[i]];
        }
    }

    // Every roster uses Random.sample's small population branch (n <= 12).
    sample(items, count) {
        const pool = [...items];
        return Array.from({ length: count }, () => {
            const index = this.below(pool.length);
            const item = pool[index];
            pool[index] = pool[pool.length - 1];
            pool.pop();
            return item;
        });
    }
}
