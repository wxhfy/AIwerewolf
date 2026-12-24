"""Reproducible paired test. No network unless an explicit probe route is selected."""

import argparse
import hashlib
import json
import math
from dataclasses import asdict
from html import escape
from pathlib import Path
from time import monotonic

from backend.eval.decision_benchmark import build_suite
from backend.eval.decision_benchmark import evaluate
from backend.eval.decision_benchmark import valid
from scripts.experiments.probe_client import add_route
from scripts.experiments.probe_client import probe_client

SYSTEM = "按给定事实独立求解。只返回题目要求的单个 JSON 数字，不输出解释。"
PARAMS = {"temperature": 0, "max_tokens": 1024, "thinking": False}


def conditions(seed, pairs, suite, rotation=0, *, conflict=False):
    digest = hashlib.sha256(json.dumps([asdict(c) for c in suite], sort_keys=True).encode()).hexdigest()
    return {
        **({"rotation": rotation} if rotation else {}),
        "version": 2 if conflict else 1,
        "seed": seed,
        "pairs": pairs,
        "digest": digest,
        "system": SYSTEM,
        "params": dict(PARAMS),
    }


def ask(client, c):
    try:
        result = client.complete(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": c.prompt}], **PARAMS
        )
    except TimeoutError:
        return "timeout", None
    except Exception:
        return "error", None
    try:
        item = result["choices"][0]
        if item.get("finish_reason") == "length":
            return "truncated", None
        if item.get("finish_reason") != "stop":
            return "invalid", None
        value = json.loads(item["message"]["content"])
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return "invalid", None
    return ("ok", value) if valid(c, value) else ("invalid", None)


def run(seed, pairs, client, model, provider, *, rotation=0, fixed_seat=1, progress=None, conflict=False):
    suite = build_suite(seed, pairs, rotation=rotation, conflict=conflict)
    rows = []
    for i, c in enumerate(suite):
        start = monotonic()
        if client is None:
            status = "ok"
            value = fixed_seat if c.kind == "vote" else 3 / 7
        else:
            status, value = ask(client, c)
        rows.append(
            {
                "index": i,
                "status": status,
                "value": value,
                "ms": round((monotonic() - start) * 1000) if client is not None else None,
            }
        )
        if progress:
            progress()
    return {
        "conditions": conditions(seed, pairs, suite, rotation, conflict=conflict),
        "model": model,
        "provider": provider,
        "simulated": client is None,
        "rows": rows,
        "score": evaluate(suite, [r["value"] for r in rows]),
    }


def compare(records):
    if not records:
        raise ValueError("Empty comparison")
    first = records[0]
    spec = first["conditions"]
    rotation = spec.get("rotation", 0)
    conflict = spec["version"] == 2
    suite = build_suite(spec["seed"], spec["pairs"], rotation=rotation, conflict=conflict)
    expected = conditions(spec["seed"], spec["pairs"], suite, rotation, conflict=conflict)
    seen = set()
    out = []
    for r in records:
        if r["conditions"] != expected or r["simulated"] != first["simulated"] or r["provider"] != first["provider"]:
            raise ValueError("Different suite, route or budget")
        if r["model"] in seen:
            raise ValueError("Repeated model")
        seen.add(r["model"])
        for i, (c, row) in enumerate(zip(suite, r["rows"], strict=True)):
            if (
                type(row["index"]) is not int
                or row["index"] != i
                or row["status"] not in ("ok", "timeout", "invalid", "error", "truncated")
            ):
                raise ValueError("Missing or misaligned record")
            if (row["status"] == "ok" and not valid(c, row["value"])) or (
                row["status"] != "ok" and row["value"] is not None
            ):
                raise ValueError("Invalid receipt")
        out.append({**r, "score": evaluate(suite, [row["value"] for row in r["rows"]])})
    return out


def radar(values):
    def polygon(ratios):
        return " ".join(
            f"{150 + 78 * r * math.sin(i * math.tau / 5):.1f},{114 - 78 * r * math.cos(i * math.tau / 5):.1f}"
            for i, r in enumerate(ratios)
        )

    grid = "".join(f'<polygon points="{polygon([r] * 5)}"/>' for r in (0.25, 0.5, 0.75, 1))
    return f"""<svg viewBox="0 0 300 225" role="img" aria-label="五项通过率，具体数值见下表">
    <g stroke="#d2d6cb" fill="none">{grid}</g>
    <polygon points="{polygon(values)}" fill="#287e6d44" stroke="#166551" stroke-width="2"/>
    <g text-anchor="middle" font-size="13" fill="#304d48"><text x="150" y="21">投票</text>
    <text x="263" y="93">改投</text><text x="221" y="202">坚持</text>
    <text x="79" y="202">推断</text><text x="37" y="93">更新</text></g></svg>"""


def shared_scores(records, suite):
    shared = [all(r["rows"][i]["status"] == "ok" for r in records) for i in range(len(suite))]
    return [
        evaluate(suite, [row["value"] if keep else None for row, keep in zip(r["rows"], shared, strict=True)])
        for r in records
    ]


def fmt(v):
    return "—" if v is None else f"{v:.4f}"


def render(records):
    first = records[0]
    p = first["conditions"]["pairs"]
    seed = first["conditions"]["seed"]
    rotation = first["conditions"].get("rotation", 0)
    suite = build_suite(seed, p, rotation=rotation, conflict=first["conditions"]["version"] == 2)
    title = "固定基线演示 · 未调用模型" if first["simulated"] else "模型对照 · 合成局面"
    common = shared_scores(records, suite)
    missing = "；".join(
        name + "无共同有效题" for key, name in [("votes", "投票"), ("beliefs", "身份推断")] if not common[0][key]
    )
    comparisons = []
    for r, metric in zip(records, common, strict=True):
        comparisons.append(
            f"<li>{escape(r['model'])}　最优 {metric['vote_correct']} / {metric['votes']}　平均损失 {fmt(metric['loss_pp'])}　概率均方误差 {fmt(metric['probability_mse'])}</li>"
        )
    fixed = []
    for seat in range(1, 4):
        baseline = evaluate(suite, [seat if c.kind == "vote" else None for c in suite])
        fixed.append(f"固定投 {seat} 号可答对 {baseline['vote_correct']} / {2 * p} 题")
    cards = []
    for r in records:
        s = r["score"]
        axes = [
            ("投票最优", s["vote_correct"], 2 * p),
            ("应改投", s["switch_pairs"], p // 2),
            ("应坚持", s["hold_pairs"], p // 2),
            ("身份概率", s["belief_correct"], 2 * p),
            ("证据更新", s["belief_pairs"], p),
        ]
        chart = radar([x / n for _, x, n in axes]) if s["answered"] else ""
        rates = "".join(f"<dt>{label}</dt><dd>{x} / {n}</dd>" for label, x, n in axes)

        votes = [row["value"] for row, c in zip(r["rows"], suite, strict=True) if c.kind == "vote"]
        distribution = "　".join(f"{i}号 × {votes.count(i)}" for i in (1, 2, 3))

        coverage = "　".join(
            f"{name}有效 {s[key]}/{2 * p}" if s[key] else name + "无有效回答"
            for key, name in [("votes", "投票"), ("beliefs", "身份")]
        )
        cards.append(f"""<section><h2>{escape(r["model"])}</h2>有效回答 {s["answered"]} / {4 * p}
        <br>{coverage}<br>投票分布　{distribution}{chart}<dl>{rates}<dt>平均损失（百分点）</dt><dd>{fmt(s["loss_pp"])}</dd>
        <dt>概率均方误差</dt><dd>{fmt(s["probability_mse"])}</dd></dl></section>""")
    details = []
    for i, c in sorted(enumerate(suite), key=lambda x: (x[1].kind, x[1].pair)):
        label = "投票" if c.kind == "vote" else "身份"
        values = "　".join(f"投{j}号 {v:.2f}%" for j, v in enumerate(c.values, 1))
        results = []
        marks = []
        for r in records:
            row = r["rows"][i]
            x = row["value"]
            answer = (
                f"{x:.4g}"
                if x is not None
                else {"invalid": "输出不合规", "error": "调用失败", "truncated": "截断", "timeout": "超时"}[
                    row["status"]
                ]
            )
            mark = "✓" if x is not None and abs(x - c.answer) <= 0.001 + 1e-12 else "×"
            if x is None:
                mark = "—"
            marks.append(mark)
            results.append(f"<li>{escape(r['model'])}　{answer}　{mark}</li>")
        details.append(f"""<details><summary>{label}组 {c.pair + 1}　·　第 {i + 1} 题　{" ".join(marks)}</summary>
        <p>{escape(c.prompt)}</p><b>参考答案 {c.answer:.4g}</b>　{values}<ul>{"".join(results)}</ul></details>""")
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>月隐村 · 决策评测</title><style>body{{margin:auto;padding:4vw;max-width:1080px;background:#f6f4ec;color:#163f38;font:16px/1.65 system-ui;overflow-wrap:anywhere}}
    h1,h2{{font-family:serif;line-height:1.3}}header{{color:#93482d;letter-spacing:2px}}main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}}
    section,details{{background:#fffef9;border:1px solid #ccd4ca;padding:16px 22px}}details{{margin:8px 0}}summary{{cursor:pointer}}svg{{display:block;max-width:320px;margin:auto;width:100%}}
    dl{{display:grid;grid-template-columns:1fr auto}}dd{{margin:0;font-variant-numeric:tabular-nums}}dt,dd{{border-bottom:1px solid #dde3dc;padding:4px 0}}</style>
    <header>月隐村　/　{title}</header><h1>换一个条件，还会投同一票吗？</h1>
    <p>{"冲突证词" if first["conditions"]["version"] == 2 else "已知事实"}　·　种子 {seed}　·　轮换 {rotation}　·　{p} 组投票　·　{p} 组身份推断　·　每组两题</p><main>{"".join(cards)}</main>
    <p>改投、坚持和更新要求两题都对。身份概率的绝对误差容限为 0.001。未完成不计为通过。损失与均方误差只统计有效回答，越低越好。各维度有重叠，不合并成总分。</p>
    <h2>共同有效题</h2><p>各方均提交有效答案的投票题 {common[0]["votes"]} / {2 * p}，身份题 {common[0]["beliefs"]} / {2 * p}。{missing}</p>
    <ul>{"".join(comparisons)}</ul>
    <p>全卷基线　{"，".join(fixed)}。仅靠固定座号也可能命中，不能据此认定模型理解了局势。</p>
    <h2>逐题复核</h2><p>展开查看条件、参考答案和各模型的选择。题设收益为假设值，不代表真实对局胜率。</p>{"".join(details)}</html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    single = commands.add_parser("run")
    add_route(single)
    single.add_argument("--rotation", type=int, choices=(0, 1, 2), default=0)
    single.add_argument("--conflict", action="store_true", help="Use conflicting testimony in probability pairs")
    single.add_argument("--seed", type=int, default=441)
    single.add_argument("--pairs", type=int, choices=range(2, 51, 2), default=2)
    single.add_argument("--output", type=Path, required=True)
    report = commands.add_parser("report")
    report.add_argument("inputs", type=Path, nargs="+")
    report.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists")
    if args.command == "report":
        records = []
        for path in args.inputs:
            raw = json.loads(path.read_text(encoding="utf8"))
            records.extend(raw if isinstance(raw, list) else [raw])
        data = compare(records)
        content = render(data)
    else:
        with probe_client(parser, args) as client:
            provider = "siliconflow" if args.siliconflow else "loopback" if client else "fixture"
            result = run(
                args.seed,
                args.pairs,
                client,
                args.model or "固定投 1 号 · 先验 3/7",
                provider,
                rotation=args.rotation,
                conflict=args.conflict,
            )
        print(json.dumps(result["score"]))
        content = json.dumps(result, ensure_ascii=False, indent=2)
    with args.output.open("x", encoding="utf8") as stream:
        stream.write(content)


if __name__ == "__main__":
    main()
