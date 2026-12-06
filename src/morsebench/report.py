"""Aggregate evaluation runs into tables."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

TIERS = ("easy", "medium", "hard")


def load_run(path: str | Path) -> list[dict]:
    rows = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            rows[d["problem_id"]] = d  # last record wins (resumed runs)
    return list(rows.values())


def summarize(rows: list[dict], total_by_tier: dict[str, int] | None = None) -> dict:
    by_tier: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_tier[r.get("tier", "?")].append(r)
    solved = [r for r in rows if r["solved"]]
    s = {
        "model": rows[0]["model"] if rows else "?",
        "mode": rows[0]["mode"] if rows else "?",
        "attempted": len(rows),
        "solved": len(solved),
        "rate": len(solved) / len(rows) if rows else 0.0,
        "tiers": {t: (sum(r["solved"] for r in by_tier[t]), len(by_tier[t])) for t in TIERS},
        "avg_checks": sum(r["checks"] for r in rows) / max(len(rows), 1),
        "avg_checks_solved": sum(r["checks"] for r in solved) / max(len(solved), 1),
        "input_tokens": sum(r.get("input_tokens", 0) for r in rows),
        "output_tokens": sum(r.get("output_tokens", 0) for r in rows),
        "errors": sum(1 for r in rows if r.get("error")),
        "statuses": Counter(s for r in rows for s in r.get("statuses", [])),
    }
    return s


def tactic_table(rows: list[dict]) -> list[tuple[str, int]]:
    """For hammer runs: problems solved by each tactic."""
    c: Counter = Counter()
    for r in rows:
        for e in r.get("events", []):
            if e.get("type") == "tactic" and e["status"] == "proved":
                c[e["tactic"]] += 1
    return c.most_common()


def markdown(paths: list[str]) -> str:
    lines = [
        "| run | mode | solved | easy | medium | hard | avg checks | tokens in/out |",
        "|---|---|---|---|---|---|---|---|",
    ]
    extra = []
    for p in paths:
        rows = load_run(p)
        s = summarize(rows)

        def cell(t: str, s=s) -> str:
            a, b = s["tiers"][t]
            return f"{a}/{b}" if b else "–"

        tok = (
            f"{s['input_tokens'] / 1e6:.2f}M / {s['output_tokens'] / 1e6:.2f}M" if s["input_tokens"] else "–"
        )
        lines.append(
            f"| {s['model']} | {s['mode']} | **{s['solved']}/{s['attempted']}** "
            f"({100 * s['rate']:.1f}%) | {cell('easy')} | {cell('medium')} | {cell('hard')} "
            f"| {s['avg_checks']:.1f} | {tok} |"
        )
        if s["mode"] == "hammer":
            tt = tactic_table(rows)
            extra.append("\n| tactic | problems solved |\n|---|---|")
            extra += [f"| `{t}` | {n} |" for t, n in tt]
    return "\n".join(lines + extra) + "\n"
