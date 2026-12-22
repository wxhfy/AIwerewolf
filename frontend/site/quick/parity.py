"""Compare each browser replay with a fresh Python QuickTable at the same revision.

Run `python parity.py` here, or use `--output cases.jsonl` to generate once and
`node parity.mjs cases.jsonl` to recheck JS edits. `--seeds 0:5` runs every
board, role and bot version at each seed from 0 through 4.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from random import Random
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

# Exercise the real rules and replay code without package initializers
# that import the database worker and model clients. Pages has only stdlib.
for package in ("backend.application.matches", "backend.eval"):
    module = ModuleType(package)
    module.__path__ = [str(ROOT.joinpath(*package.split(".")))]
    sys.modules.setdefault(package, module)

from backend.application.matches.quick import QuickTable
from backend.application.matches.table_branches import compare_branches
from backend.engine.models import EventType
from backend.engine.models import Phase
from backend.engine.rules import get_role_configuration
from backend.eval.game_replay import extract_vote_snapshot
from backend.eval.game_replay import recompute_vote_flip


def seed_range(value):
    try:
        low, high = map(int, value.split(":"))
        if 0 <= low < high <= 2**32:
            return range(low, high)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected START:STOP within the uint32 seed range (exclusive stop)")


def games(seeds):
    index = 0
    # Keep the original seed sequence and append newer replay versions.
    for versions in ((1, 2, 3, 4, 5, 6, 7), (8,), (9,), (10,)):
        for seed in seeds if seeds is not None else [None]:
            for count in (8, 9, 10, 12):
                roles = dict.fromkeys(role.value for role in get_role_configuration(count))
                for version in versions:
                    for choice in ("watch", None, *roles):
                        watch = choice == "watch"
                        yield {
                            "seed": seed if seed is not None else (index * 2654435761) & 0xFFFFFFFF,
                            "count": count,
                            "mode": "watch" if watch else "play",
                            "role": None if watch else choice,
                            "bot_version": version,
                            "moves": [],
                        }
                        index += 1


def replay_fixtures():
    for v in (9, 10):
        for seat, question in (
            (6, "要是3号翻了狼，你怎么解释这张金水？"),
            (7, "要是5号翻了好人，你怎么解释这张查杀？"),
        ):
            yield {
                "seed": 0,
                "count": 9,
                "mode": "play",
                "role": "Villager",
                "bot_version": v,
                "moves": [{"option": "stay"}, {"option": "vote:5"}, {"option": f"press:{seat}", "speech": question}],
            }
    for speech in ("我是预言家，第一夜我验了2号，是查杀。", "我是预言家，查杀2号吗？", "我是预言家，2号金水。"):
        yield {
            "seed": 60003,
            "count": 9,
            "mode": "play",
            "role": "Seer",
            "bot_version": 8,
            "moves": [
                {"option": "divine:2"},
                {"option": "stay"},
                {"option": "vote:3"},
                {"option": "talk", "speech": speech},
                {"option": "vote:2"},
            ],
        }
    # A one-vote counterfactual and a question from a public Pages playthrough.
    opening = [{"option": "stay"}, {"option": "vote:3"}, {"option": "talk", "speech": "我怀疑3号。"}]
    for reply in ("cite:23", "pass"):
        for moves in (opening, [*opening, {"option": reply}, {"option": "vote:4"}]):
            yield {"seed": 1, "count": 9, "mode": "play", "role": "Villager", "bot_version": 6, "moves": moves}
    yield {
        "seed": 3202130269,
        "count": 9,
        "mode": "play",
        "role": "Seer",
        "bot_version": 6,
        "moves": [
            {"option": "divine:4"},
            {"option": "join"},
            {"option": "talk", "speech": "我是预言家，首夜查验4号北辰是狼。今天先出4号。"},
            {"option": "press:6", "speech": "6号，你竞选时只说听8号发言，现在为什么突然说昨晚验了8号？"},
        ],
    }


def flip_cases(state):
    """Compare legal single-ballot edits with the Track B replay engine at game end."""
    roles = {p.id: p.role.value for p in state.players}
    for day in sorted({e.day for e in state.events if e.type == EventType.VOTE_CAST and e.phase == Phase.DAY_VOTE}):
        snap = extract_vote_snapshot(state.events, day, roles=roles)
        if not snap:
            raise RuntimeError(f"Cannot reconstruct ballots for day {day}")
        targets = snap.pk_targets or snap.eligible_targets
        edits = []
        for voter, original in snap.votes:
            for new in sorted(targets - {original, voter}, key=int):
                result = recompute_vote_flip(snap, voter, new)
                edits.append([int(voter), int(new), result["resolution"], result["new_tally"]])
        yield {"day": day, "pk": bool(snap.pk_targets), "edits": edits}


def write_case(stream, game, table, flips=()):
    case = {"game": game, "expected": table, "flips": list(flips)}
    # One deterministic continuation per eligible round. Prefer a tie when
    # available to exercise speeches, restricted revotes and new votes.
    case["branches"] = []
    for flip in case["flips"]:
        edits = flip["edits"]
        if not edits:
            continue
        voter, target, *_ = next((e for e in edits if e[2] == "pk_required"), edits[game["seed"] % len(edits)])
        seq = next(
            e["seq"]
            for e in table["events"]
            if e["kind"] == "vote"
            and e["day"] == flip["day"]
            and e["text"] == ("加赛" if flip["pk"] else "放逐")
            and e["actor"] == voter
        )
        case["branches"].append([seq, target, compare_branches(game, table, seq, target)])
    # 从第一处可改票的分支出发。旧存档的夜间计划继续覆盖，新计划按每一步重算的候选逐次推进。
    if case["branches"]:
        seq, target, _ = case["branches"][0]
        path = "control" if game["seed"] % 2 else "changed"
        edits = []
        plan = {"path": path, "edits": edits}
        pair = compare_branches(game, table, seq, target, plan)
        stages = {"night": 0, "vote": 1, "pk": 2}
        nights_only = game["seed"] % 3 == 0
        previous = (0, 0)
        for step in range(2 if nights_only else 4):
            arm = pair[path]
            choices = arm["night_choices"] + ([] if nights_only else arm["ballot_choices"])
            remaining = [c for c in choices if (c["day"], stages[c.get("round", "night")]) > previous]
            if not remaining:
                break
            if not nights_only:
                upcoming = min((c["day"], stages[c.get("round", "night")]) for c in remaining)
                remaining = [c for c in remaining if (c["day"], stages[c.get("round", "night")]) == upcoming]
            choice = remaining[(game["seed"] + step) % len(remaining)]
            previous = (choice["day"], stages[choice.get("round", "night")])
            option = next(o for o in choice["options"] if o != choice["base"])
            edit = {"day": choice["day"], "seat": choice["seat"], "option": option}
            if not nights_only:
                edit["round"] = choice.get("round", "night")
            edits.append(edit)
            pair = compare_branches(game, table, seq, target, plan)
        case["plan_branch"] = [seq, target, plan, pair]
        if edits:
            # 最后一步作为对照点，验证所有替代行动，也验证择一实际续演与预览一致。
            last = edits[-1]
            point = {"day": last["day"], "seat": last["seat"], "round": last.get("round", "night")}
            probe = {"path": path, "edits": edits[:-1], "explore": point}
            arm = compare_branches(game, table, seq, target, probe)[path]
            case["alternatives"] = arm["alternatives"]
    stream.write(json.dumps(case, ensure_ascii=False, separators=(",", ":")) + "\n")


def generate(stream, seeds):
    matches = turns = 0
    for game in replay_fixtures():
        write_case(stream, game, QuickTable(**game).play_turn())
        turns += 1
    for game in games(seeds):
        # Player choices use a separate stream, independent of bot randomness.
        player = Random(game["seed"] ^ 0xAA55)
        for revision in range(128):
            engine = QuickTable(**game)
            table = engine.play_turn()
            if table["revision"] != revision:
                raise RuntimeError(f"unexpected Python revision at {game}")
            write_case(stream, game, table, flip_cases(engine.state) if table["winner"] else ())
            turns += 1
            if table["winner"]:
                matches += 1
                break
            choice = player.choice(table["prompt"]["options"])
            move = {"option": choice["id"]}
            if choice["type"] in {"talk", "press"}:
                move["speech"] = player.choice(
                    (
                        "我怀疑 3 号。",
                        "我不投 4 号。",
                        "发言：好。\n\n今天投 ２ 号。",
                        "过。",
                        "我保３号。",
                        "４号，你投谁？",
                        "我跳预言家，查杀2号。",
                        "你同意三号的说法吗？",
                        "你为什么投他？",
                        "别投３号，改投四号。",
                        "你上次投了谁？",
                        "三号的查杀是真的吗？",
                    )
                )
            game["moves"].append(move)
        else:
            raise RuntimeError(f"Python game did not finish: {game}")
    print(f"Python: {matches} games, {turns} snapshots", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=seed_range, metavar="START:STOP", help="one full matrix per seed")
    parser.add_argument("--output", type=Path, help="write JSONL fixtures without running Node")
    args = parser.parse_args()
    if args.output:
        with args.output.open("w", encoding="utf-8") as stream:
            generate(stream, args.seeds)
        return 0
    with subprocess.Popen(["node", Path(__file__).with_suffix(".mjs")], stdin=subprocess.PIPE, encoding="utf-8") as js:
        try:
            with js.stdin:
                generate(js.stdin, args.seeds)
        except BrokenPipeError:
            return js.wait() or 1
        return js.wait()


if __name__ == "__main__":
    sys.exit(main())
