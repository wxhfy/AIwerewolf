"""Export two anonymized review packets or compare two completed independent ratings."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

MATERIAL = ("question", "public_evidence", "reply")


def _items(samples: list[dict]) -> list[dict]:
    if not isinstance(samples, list) or not samples:
        raise ValueError("A nonempty sample set is required")
    rows = []
    seen = set()
    for sample in samples:
        if not isinstance(sample, dict) or not all(
            isinstance(sample.get(k), str) and sample[k].strip() for k in ("question", "reply")
        ):
            raise ValueError("Missing question or reply")
        facts = sample.get("public_evidence")
        if not isinstance(facts, list) or any(not isinstance(fact, str) for fact in facts):
            raise ValueError("Expected public statements")
        public = {key: sample[key] for key in MATERIAL}
        digest = hashlib.sha256(json.dumps(public, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        if digest in seen:
            raise ValueError("Duplicate review item")
        seen.add(digest)
        rows.append({"id": digest, **public, "answers": None, "facts": None})
    return rows


def packet(samples: list[dict], *, seed: int) -> list[dict]:
    rows = _items(samples)
    random.Random(seed).shuffle(rows)
    return rows


def _index(submitted, expected):
    if not isinstance(submitted, list) or len(submitted) != len(expected):
        raise ValueError("Missing or extra ratings")
    ratings = {}
    for row in submitted:
        if not isinstance(row, dict):
            raise ValueError("Invalid rating")
        key = row.get("id")
        if not isinstance(key, str) or key not in expected or key in ratings:
            raise ValueError("Unexpected review ID")
        if any(row.get(k) != expected[key][k] for k in MATERIAL):
            raise ValueError("Review materials changed")
        if any(type(row.get(k)) is not bool for k in ("answers", "facts")):
            raise ValueError("Rate both dimensions with true or false")
        ratings[key] = row
    return ratings


def calibrate(samples, first, second):
    reference = _items(samples)
    predictions = {row["id"]: sample.get("predicted") for row, sample in zip(reference, samples, strict=True)}
    if any(type(x) is not bool for x in predictions.values()):
        raise ValueError("Expected a boolean direct-answer prediction for every item")
    expected = {r["id"]: r for r in reference}
    a, b = _index(first, expected), _index(second, expected)
    n = len(a)
    report = {"items": n}
    for dimension in ("answers", "facts"):
        agree = [k for k in a if a[k][dimension] == b[k][dimension]]
        pa, pb = (sum(r[dimension] for r in entries.values()) / n for entries in (a, b))
        chance = pa * pb + (1 - pa) * (1 - pb)
        report[dimension] = {
            "agreed": len(agree),
            "disputed": n - len(agree),
            "agreement": round(len(agree) / n, 4),
            "kappa": None if chance == 1 else round((len(agree) / n - chance) / (1 - chance), 4),
        }
        if dimension == "answers":
            confusion = dict.fromkeys(("tp", "fp", "tn", "fn"), 0)
            for k in agree:
                guessed = predictions[k]
                confusion[("t" if a[k][dimension] == guessed else "f") + ("p" if guessed else "n")] += 1
            report[dimension]["confusion"] = confusion
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export", type=Path)
    group.add_argument("--ratings", type=Path, nargs=2)
    args = parser.parse_args()
    records = json.loads(args.samples.read_text(encoding="utf-8"))
    if args.export:
        packets = [packet(records, seed=i) for i in (1, 2)]
        args.export.mkdir(parents=True, exist_ok=False)
        for name, rows in zip(("a", "b"), packets, strict=True):
            (args.export / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        if args.ratings[0].samefile(args.ratings[1]):
            parser.error("Two separate rating files are required")
        print(
            json.dumps(calibrate(records, *(json.loads(p.read_text(encoding="utf-8")) for p in args.ratings)), indent=2)
        )


if __name__ == "__main__":
    main()
