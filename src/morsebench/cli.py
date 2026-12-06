"""Command line interface: ``morsebench <command> ...``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .problems import Benchmark


def _verifier_factory(args):
    from .verify import Verifier

    return lambda: Verifier(args.lean, backend=args.backend, timeout=args.timeout)


def cmd_build(args) -> int:
    from .pipeline import build_and_validate

    rep = build_and_validate(Path(args.lean), Path(args.bench), extract=not args.no_extract)
    print(json.dumps({k: v for k, v in rep.items() if k != "reference_failures"}, indent=1))
    return 0 if rep["reference_verified"] == rep["problems"] else 1


def cmd_list(args) -> int:
    bench = Benchmark.load(args.bench)
    for p in bench.split(args.split):
        print(f"{p.id:55s} {p.tier:7s} {p.module.removeprefix('DiscreteMorse.')}")
    return 0


def cmd_show(args) -> int:
    from .prompts import problem_prompt

    bench = Benchmark.load(args.bench)
    print(problem_prompt(bench, bench.get(args.id)))
    return 0


def cmd_check(args) -> int:
    bench = Benchmark.load(args.bench)
    prob = bench.get(args.id)
    if args.reference:
        proof = bench.reference[prob.id]
    elif args.proof_file == "-":
        proof = sys.stdin.read()
    else:
        proof = Path(args.proof_file).read_text()
    v = _verifier_factory(args)()
    try:
        verdict = v.verify(prob, proof)
    finally:
        v.close()
    print(verdict.feedback())
    return 0 if verdict.ok else 1


def cmd_eval(args) -> int:
    from .agent import Budget, ToolAgent, WholeProofProver
    from .baselines import Hammer
    from .evaluate import VerifierPool, evaluate
    from .models import make_model
    from .search import PremiseIndex

    bench = Benchmark.load(args.bench)
    problems = bench.split(args.split)
    if args.ids:
        wanted = set(args.ids.split(","))
        problems = [p for p in problems if p.id in wanted]
    if args.limit:
        problems = problems[: args.limit]
    budget = Budget(
        max_turns=args.max_turns,
        max_checks=args.max_checks,
        max_seconds=args.max_seconds,
        max_tokens_per_call=args.max_tokens,
    )
    if args.mode == "hammer":

        def make(v):
            return Hammer(v)
    else:
        model = make_model(args.model, thinking_budget=args.thinking)
        index = PremiseIndex(bench.premises)
        if args.mode == "agent":

            def make(v):
                return ToolAgent(model, bench, v, budget, args.temperature, index)
        else:

            def make(v):
                return WholeProofProver(model, bench, v, args.samples, args.repair, args.temperature, budget)

    out = (
        args.out
        or f"results/{args.mode}-{(args.model or 'hammer').replace(':', '_').replace('/', '_')}-{args.split}.jsonl"
    )
    pool = VerifierPool(_verifier_factory(args), args.workers)
    try:
        res = evaluate(problems, make, pool, out, workers=args.workers, resume=not args.no_resume)
    finally:
        pool.close()
    print(f"solved {sum(t.solved for t in res)}/{len(res)} (this session); results in {out}")
    return 0


def cmd_report(args) -> int:
    from .report import markdown

    md = markdown(args.runs)
    if args.md:
        Path(args.md).write_text(md)
    print(md)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="morsebench", description=__doc__)
    ap.add_argument("--bench", default="benchmark", help="benchmark directory")
    ap.add_argument("--lean", default="lean", help="Lean project directory")
    ap.add_argument("--backend", default="repl", choices=["repl", "cli"])
    ap.add_argument("--timeout", type=float, default=300.0, help="seconds per Lean check")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="extract and validate the benchmark")
    b.add_argument("--no-extract", action="store_true")
    b.set_defaults(fn=cmd_build)

    li = sub.add_parser("list", help="list problems of a split")
    li.add_argument("--split", default="all")
    li.set_defaults(fn=cmd_list)

    sh = sub.add_parser("show", help="print the prompt of a problem")
    sh.add_argument("id")
    sh.set_defaults(fn=cmd_show)

    ch = sub.add_parser("check", help="verify a proof of one problem")
    ch.add_argument("id")
    g = ch.add_mutually_exclusive_group(required=True)
    g.add_argument("--proof-file")
    g.add_argument("--reference", action="store_true")
    ch.set_defaults(fn=cmd_check)

    ev = sub.add_parser("eval", help="run a prover on a split")
    ev.add_argument("--mode", choices=["agent", "whole", "hammer"], default="agent")
    ev.add_argument("--model", help="e.g. anthropic:claude-sonnet-5-5, deepseek:deepseek-chat")
    ev.add_argument("--split", default="mini")
    ev.add_argument("--ids", help="comma-separated problem ids")
    ev.add_argument("--limit", type=int)
    ev.add_argument("--workers", type=int, default=1)
    ev.add_argument("--out")
    ev.add_argument("--no-resume", action="store_true")
    ev.add_argument("--max-turns", type=int, default=24)
    ev.add_argument("--max-checks", type=int, default=40)
    ev.add_argument("--max-seconds", type=float, default=1800)
    ev.add_argument("--max-tokens", type=int, default=8192)
    ev.add_argument("--temperature", type=float)
    ev.add_argument("--thinking", type=int, default=0, help="Anthropic thinking budget")
    ev.add_argument("--samples", type=int, default=4, help="whole mode: pass@k")
    ev.add_argument("--repair", type=int, default=0, help="whole mode: repair rounds")
    ev.set_defaults(fn=cmd_eval)

    rp = sub.add_parser("report", help="summarize result files")
    rp.add_argument("runs", nargs="+")
    rp.add_argument("--md")
    rp.set_defaults(fn=cmd_report)

    args = ap.parse_args(argv)
    if args.cmd == "eval" and args.mode != "hammer" and not args.model:
        ap.error("--model is required for agent/whole modes")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
