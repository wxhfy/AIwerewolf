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

# Load the real quick.py and timeline.py without the package initializer,
# which also imports the database worker. The Pages runner has only stdlib.
matches = ModuleType("backend.application.matches")
matches.__path__ = [str(ROOT / "backend/application/matches")]
sys.modules.setdefault(matches.__name__, matches)

from backend.application.matches.quick import QuickTable
from backend.engine.rules import get_role_configuration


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
    for seed in seeds if seeds is not None else [None]:
        for count in (8, 9, 10, 12):
            roles = dict.fromkeys(role.value for role in get_role_configuration(count))
            for version in (1, 2, 3, 4, 5):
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


def generate(stream, seeds):
    matches = turns = 0
    for game in games(seeds):
        # Player choices use a separate stream, independent of bot randomness.
        player = Random(game["seed"] ^ 0xAA55)
        for revision in range(128):
            table = QuickTable(**game).play_turn()
            if table["revision"] != revision:
                raise RuntimeError(f"unexpected Python revision at {game}")
            stream.write(
                json.dumps({"game": game, "expected": table}, ensure_ascii=False, separators=(",", ":")) + "\n"
            )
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
