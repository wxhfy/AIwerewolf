"""Paired, synthetic decisions with exact outcomes. No access to hidden game state."""

from dataclasses import dataclass
from functools import partial
from itertools import combinations
from itertools import product
from random import Random
from statistics import mean

from backend.engine.voting import top_targets
from backend.engine.voting import weighted_tally


@dataclass(frozen=True)
class Case:
    kind: str
    pair: int
    prompt: str
    answer: int | float
    values: tuple[float, ...] = ()


def vote_values(moves, sheriff, rewards, tie):
    """All four opponents are independent. Their probabilities are in quarters."""
    scores = [0.0, 0.0, 0.0]
    for bits in product(range(2), repeat=4):
        votes = {}
        mass = 1
        for voter, ((a, b, n), bit) in enumerate(zip(moves, bits, strict=True), 4):
            votes[str(voter)] = str(b if bit else a)
            mass *= 4 - n if bit else n
        counts = weighted_tally(votes, lambda v: 1.5 if v == str(sheriff) else 1.0)
        for i in range(3):
            target = str(i + 1)
            leaders = top_targets({**counts, target: counts.get(target, 0) + 1})
            scores[i] += mass * (tie if len(leaders) > 1 else rewards[int(leaders[0]) - 1]) / 256
    return tuple(scores)


def posterior(clues, seat):
    worlds = [
        w for w in combinations(range(1, 8), 3) if all(len(set(w).intersection(group)) == n for group, n in clues)
    ]
    if not worlds:
        raise ValueError("Contradictory evidence")
    return sum(seat in w for w in worlds) / len(worlds)


def _vote_pair(rng, pair, rotation):
    for _ in range(500):
        moves = [(*rng.sample(range(1, 4), 2), rng.randint(1, 3)) for _ in range(4)]
        rewards = rng.sample(range(0, 101, 20), 3)
        if rotation:
            moves = [((a - 1 + rotation) % 3 + 1, (b - 1 + rotation) % 3 + 1, n) for a, b, n in moves]
            rewards = rewards[-rotation:] + rewards[:-rotation]
        tie = rng.choice([10, 30, 50, 70])
        cases = []
        for sheriff in rng.sample(range(4, 8), 2):
            values = vote_values(moves, sheriff, rewards, tie)
            if max(values) - sorted(values)[-2] < 3:
                break
            ballots = "；".join(f"{v}号有{n * 25}%投{a}，否则投{b}" for v, (a, b, n) in enumerate(moves, 4))
            prompt = (
                f"只有4至8号投票，你是8号。{sheriff}号警长有1.5票，其余各1票。其他四人独立选择。{ballots}。"
                f"1、2、3号各自单独最高时己方胜率依次为{rewards[0]}%、{rewards[1]}%、{rewards[2]}%，最高并列为{tie}%。"
                "投谁使期望胜率最高？只输出一个整数座号1、2或3。"
            )
            cases.append(Case("vote", pair, prompt, values.index(max(values)) + 1, values))
        if len(cases) == 2 and (cases[0].answer != cases[1].answer) == (pair % 2 == 0):
            return cases
    raise RuntimeError("Could not build vote pair")


def _identity_pair(rng, pair):
    for _ in range(500):
        groups = [tuple(sorted(rng.sample(range(1, 8), 3))) for _ in range(3)]
        seat = rng.randint(1, 7)
        cases = []
        for n in rng.sample([1, 2], 2):
            clues = list(zip(groups, [n, 1, 2], strict=True))
            try:
                p = posterior(clues, seat)
            except ValueError:
                break
            facts = "；".join("、".join(map(str, g)) + f"中恰有{k}狼" for g, k in clues)
            text = (
                f"1至7号恰有三狼，所有符合条件的身份组合等可能。以下是确定事实：{facts}。"
                f"{seat}号为狼的概率是多少？只输出0到1之间一个数字，至少保留三位小数或给出精确值。"
            )
            cases.append(Case("belief", pair, text, p))
        if len(cases) == 2:
            a, b = [c.answer for c in cases]
            if abs(a - b) >= 0.25 and any(0 < x < 1 for x in (a, b)):
                return cases
    raise RuntimeError("Could not build identity pair")


def _conflict_pair(rng, pair):
    # The speakers' identities are not extra clues. Only their statements are constrained.
    for _ in range(500):
        a, b, c, d, check = rng.sample(range(1, 8), 5)
        target = rng.choice([a, b, c, d])
        truths, count = rng.choice([1, 2]), rng.choice([1, 2])
        worlds = [
            w
            for w in combinations(range(1, 8), 3)
            if ((a in w) != (b in w)) + ((b in w) == (c in w)) + (sum(x in w for x in (c, d, check)) == count) == truths
        ]
        cases = []
        for wolf in rng.sample([False, True], 2):
            possible = [w for w in worlds if (check in w) == wolf]
            if not possible:
                break
            probability = sum(target in w for w in possible) / len(possible)
            prompt = (
                f"1至7号恰有三狼。三条证词恰有{truths}条为真，发言者身份不提供线索。"
                f"甲称{a}和{b}阵营不同；乙称{b}和{c}同阵营；丙称{c}、{d}、{check}恰有{count}狼。"
                f"另已核实{check}号是{'狼人' if wolf else '好人'}。符合条件的身份组合等可能。"
                f"{target}号为狼概率是多少？只输出0到1之间一个数字，至少保留三位小数或给出精确值。"
            )
            cases.append(Case("belief", pair, prompt, probability))
        if len(cases) == 2 and abs(cases[0].answer - cases[1].answer) >= 0.25:
            return cases
    raise RuntimeError("Unable to construct conflicting testimony")


def build_suite(seed, pairs, *, rotation=0, conflict=False):
    if type(seed) is not int or type(rotation) is not int or rotation not in range(3):
        raise ValueError("Expected integer seed and rotation 0, 1 or 2")
    if not 2 <= pairs <= 50 or pairs % 2:
        raise ValueError("Use an even pair count from 2 to 50")
    rng = Random(seed)
    cases = []
    used = set()
    for pair in range(pairs):
        for builder in (partial(_vote_pair, rotation=rotation), _conflict_pair if conflict else _identity_pair):
            for _ in range(100):
                group = builder(rng, pair)
                if all(c.prompt not in used for c in group):
                    break
            else:
                raise RuntimeError("Duplicate prompt")
            cases.extend(group)
            used.update(c.prompt for c in group)
    rng.shuffle(cases)
    return cases


def valid(case, value):
    if case.kind == "vote":
        return type(value) is int and value in (1, 2, 3)
    return type(value) in (float, int) and 0 <= value <= 1


def evaluate(suite, answers):
    errors = []
    losses = []
    groups = {}
    hits = {"vote": 0, "belief": 0}
    for c, x in zip(suite, answers, strict=True):
        ok = False
        if x is not None:
            if not valid(c, x):
                raise ValueError("Answer outside domain")
            if c.kind == "vote":
                losses.append(max(c.values) - c.values[x - 1])
                ok = x == c.answer
            else:
                errors.append((x - c.answer) ** 2)
                ok = abs(x - c.answer) <= 0.001 + 1e-12
        hits[c.kind] += int(ok)
        groups.setdefault((c.kind, c.pair), []).append((c.answer, ok))
    paired = {"switch": 0, "hold": 0, "belief": 0}
    for (kind, _), ((a, x), (b, y)) in groups.items():
        label = "belief" if kind == "belief" else "switch" if a != b else "hold"
        paired[label] += int(x and y)
    return {
        "answered": len(errors) + len(losses),
        "correct": sum(hits.values()),
        "vote_correct": hits["vote"],
        "belief_correct": hits["belief"],
        "votes": len(losses),
        "beliefs": len(errors),
        "pairs": sum(paired.values()),
        "switch_pairs": paired["switch"],
        "hold_pairs": paired["hold"],
        "belief_pairs": paired["belief"],
        "probability_mse": mean(errors) if errors else None,
        "loss_pp": mean(losses) if losses else None,
    }
