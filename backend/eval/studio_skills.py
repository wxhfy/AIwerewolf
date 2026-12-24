"""Post-game diagnostics only. Listener inputs never include roles or actual votes."""

from collections import defaultdict
from random import Random
from statistics import mean

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import ActionSpace
from backend.agent_harness.contracts import ActorRef
from backend.agent_harness.contracts import DecisionPoint
from backend.agent_harness.contracts import DecisionRequest
from backend.agent_harness.contracts import InformationState
from backend.agent_harness.contracts import MemoryScope
from backend.domains.werewolf.table_bot import choose_move
from backend.domains.werewolf.table_bot import public_stance


def belief_changes(cases, answers):
    groups = defaultdict(list)
    for case, x in zip(cases, answers, strict=True):
        if case.kind == "belief" and x is not None:
            groups[case.pair].append((case.answer, x))
    deltas = [(b - a, y - x) for group in groups.values() if len(group) == 2 for (a, x), (b, y) in [group]]
    return {
        "complete": len(deltas),
        "direction": sum(t * d > 0 for t, d in deltas),
        "delta_mae": mean(abs(t - d) for t, d in deltas) if deltas else None,
    }


def effects(actor, target, wolves, trials, votes):
    listeners = [(v, b, a) for v, b, a in trials if v not in wolves and v not in (actor, target)]
    n = len(listeners)
    net = sum((after == target) - (before == target) for _, before, after in listeners)
    matches = sum(votes.get(v) == target for v, _, _ in listeners)
    return {
        "persuade": [net, n],
        "mislead": [net, n] if actor in wolves and target not in wolves else [0, 0],
        "follow": [matches, n],
        "coordinate": [matches, n] if actor not in wolves and target in wolves else [0, 0],
    }


def _listen(seats, day, voter, history, seed):
    # A standardized ordinary villager hearing just this day's public speech.
    players = [{"id": s, "seat": int(s), "alive": True} for s in seats]
    view = {
        "players": players,
        "known_wolves": [],
        "day": day,
        "self_player": {"id": voter, "seat": int(voter), "role": "Villager"},
    }
    options = tuple(ActionOption(s, "vote", {"target_id": s}) for s in seats if s != voter)
    request = DecisionRequest(
        "probe",
        "werewolf",
        "offline",
        ActorRef(voter, "listener"),
        DecisionPoint("VOTE", 1),
        InformationState("public", "1", view, tuple(history)),
        ActionSpace(options),
        MemoryScope("probe", "offline", voter),
        domain_metadata={"request_kind": "VOTE", "bot_version": 7},
    )
    return choose_move(request, options, Random(seed))[0].option_id


def _merge(dest, counts):
    for metric, (value, total) in counts.items():
        pair = dest.setdefault(metric, [0, 0])
        pair[0] += value
        pair[1] += total


def diagnose(ballots, wolves, mapping, branches, seed):
    totals = {name: {} for name in mapping.values()}
    for (day, pk), point in ballots.items():
        if pk:
            continue
        seats = [p.id for p in point.alive_players]
        history = []
        calls = {}
        for e in point.events:
            if (
                e.day != day
                or e.visibility != "public"
                or e.type.value != "CHAT_MESSAGE"
                or e.phase.value not in ("DAY_SPEECH", "DAY_SHERIFF_CLOSING")
            ):
                continue
            payload = e.payload
            actor = payload["actor_id"]
            speech = payload["speech"]
            target = str(public_stance(speech))
            if actor in seats and target in seats and actor != target:
                calls[actor] = target
            history.append(
                {
                    "day": day,
                    "phase": e.phase.value,
                    "type": "CHAT_MESSAGE",
                    "payload": {"actor_id": actor, "speech": speech},
                }
            )
        voters = [v for v, t in point.votes.items() if t and v in seats and v not in wolves]
        rng = {v: seed * 10000 + day * 100 + int(v) for v in voters}
        heard = {v: _listen(seats, day, v, history, rng[v]) for v in voters} if calls else {}
        for actor, target in calls.items():
            without = [e for e in history if e["payload"]["actor_id"] != actor]
            trials = [
                (v, _listen(seats, day, v, without, rng[v]), heard[v]) for v in voters if v not in (actor, target)
            ]
            _merge(totals[mapping[actor]], effects(actor, target, wolves, trials, point.votes))
    for branch in branches:
        voter = str(branch["voter"])
        gain = branch["village_to_wolf"] - branch["wolf_to_village"]
        _merge(totals[mapping[voter]], {"plan": [-gain if voter in wolves else gain, branch["runs"]]})
    return totals


def summarize(games, names):
    def aggregate(items):
        data = {name: {} for name in names}
        for g in items:
            for name, metrics in g["skills"].items():
                _merge(data[name], metrics)
        return data

    if not games or not all("skills" in g for g in games):
        return None
    seeds = list(dict.fromkeys(g["seed"] for g in games))
    validation = {}
    if len(names) == 2 and len(seeds) == 10:
        a, b = names
        train = aggregate(g for g in games if g["seed"] in seeds[:5])
        for metric, (x, n) in train[a].items():
            y, m = train[b].get(metric, (0, 0))
            if not n or not m or x * m == y * n or metric == "follow":
                continue
            pick = a if x * m > y * n else b
            wins = [sum(g["teams"][g["winner"]] == pick for g in games if g["seed"] == s) for s in seeds[5:]]
            validation[metric] = {"pick": pick, "wins": wins.count(2), "losses": wins.count(0), "ties": wins.count(1)}
    return {"counts": aggregate(games), "validation": validation, "seeds": seeds}
