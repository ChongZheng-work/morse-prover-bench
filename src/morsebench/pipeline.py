"""End-to-end benchmark build: extract, choose round-tripping statements,
verify the reference proofs, write the final files."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .build import build
from .lean import LeanCLI, find_lake
from .problems import Problem, render_file
from .verify import verdict_for_span


def run_extract(lean_dir: Path) -> None:
    subprocess.run([find_lake(), "env", "lean", "scripts/Extract.lean"], cwd=lean_dir, check=True)


def _problem(d: dict, statement: str) -> Problem:
    d = dict(d, statement=statement)
    return Problem.from_dict(d)


def _run_batch(lean: LeanCLI, items: list[tuple[str, Problem, str, str]]):
    text, spans = render_file(items)
    run = lean.run(text)
    return {s.key: verdict_for_span(run, s) for s in spans}


def build_and_validate(lean_dir: Path, bench_dir: Path, extract: bool = True, log=print) -> dict:
    lean_dir, bench_dir = Path(lean_dir), Path(bench_dir)
    if extract:
        log("extracting declarations ...")
        (bench_dir / "raw").mkdir(parents=True, exist_ok=True)
        run_extract(lean_dir)
    stats = build(
        bench_dir / "raw" / "decls.jsonl", lean_dir / ".lake" / "packages" / "DiscreteMorse", bench_dir
    )
    raw = [json.loads(x) for x in (bench_dir / "problems.jsonl").read_text().splitlines()]
    refs = {
        json.loads(x)["id"]: json.loads(x)["proof"]
        for x in (bench_dir / "reference.jsonl").read_text().splitlines()
    }
    lean = LeanCLI(lean_dir, timeout=3600)

    # 1. statements: first pretty-printing variant that elaborates to the same type
    chosen: dict[str, str] = {}
    variant_used: dict[str, int] = {}
    for v in range(3):
        pending = [d for d in raw if d["id"] not in chosen and len(d["statement_candidates"]) > v]
        if not pending:
            break
        items = [
            (d["id"], _problem(d, d["statement_candidates"][v]), d["bench_name"], "by sorry") for d in pending
        ]
        verdicts = _run_batch(lean, items)
        for d in pending:
            vd = verdicts[d["id"]]
            if vd.check and vd.check.get("found", True) and vd.check["statementOk"]:
                chosen[d["id"]] = d["statement_candidates"][v]
                variant_used[d["id"]] = v
        log(f"variant {v}: {sum(1 for x in variant_used.values() if x == v)} statements round-trip")
    dropped = [d["id"] for d in raw if d["id"] not in chosen]

    # 2. reference proofs
    kept = [d for d in raw if d["id"] in chosen]
    items = [(d["id"], _problem(d, chosen[d["id"]]), d["bench_name"], refs[d["id"]]) for d in kept]
    verdicts = _run_batch(lean, items)
    # problems whose reference proof only needs a larger heartbeat budget get it
    extra_opts: dict[str, list[list[str]]] = {}
    for budget in ("400000", "800000", "1600000"):
        slow = [
            d
            for d in kept
            if not verdicts[d["id"]].ok and any("maxHeartbeats" in m.text for m in verdicts[d["id"]].messages)
        ]
        if not slow:
            break
        for d in slow:
            extra_opts[d["id"]] = [o for o in d["options"] if o[0] != "maxHeartbeats"] + [
                ["maxHeartbeats", budget]
            ]
        retry = [
            (
                d["id"],
                _problem(dict(d, options=extra_opts[d["id"]]), chosen[d["id"]]),
                d["bench_name"],
                refs[d["id"]],
            )
            for d in slow
        ]
        verdicts.update(_run_batch(lean, retry))
        log(f"heartbeats {budget}: retried {len(slow)}")
    final = []
    for d in kept:
        d = dict(d)
        d["statement"] = chosen[d["id"]]
        if d["id"] in extra_opts:
            d["options"] = extra_opts[d["id"]]
        d["statement_variant"] = ["default", "analyze", "explicit"][variant_used[d["id"]]]
        d.pop("statement_candidates", None)
        d["reference_verified"] = verdicts[d["id"]].ok
        final.append(d)
    with (bench_dir / "problems.jsonl").open("w", encoding="utf-8") as f:
        for d in final:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    failures = {d["id"]: verdicts[d["id"]].feedback(800) for d in final if not d["reference_verified"]}
    report = {
        **stats,
        "problems": len(final),
        "dropped_statement": dropped,
        "reference_verified": sum(d["reference_verified"] for d in final),
        "reference_failures": failures,
        "statement_variants": {
            k: sum(1 for d in final if d["statement_variant"] == k)
            for k in ("default", "analyze", "explicit")
        },
    }
    (bench_dir / "build_report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    return report
