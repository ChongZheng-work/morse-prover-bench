"""Prompts for the agent and whole-proof modes."""

from __future__ import annotations

import re

from .problems import Benchmark, Problem

LEAN_VERSION = "Lean 4 (v4.36.0) with Mathlib (v4.36.0)"

AGENT_SYSTEM = f"""You are an expert in {LEAN_VERSION} and in discrete Morse theory.
You prove theorems of the Lean library `DiscreteMorse` (a formalization of discrete Morse
theory: simplicial complexes, gradient vector fields, Morse complexes, birth-death transitions,
Morse ensembles).

Rules of the benchmark:
- You may use all of Mathlib and every `DiscreteMorse` result declared *before* the target
  theorem. The target itself and all later results are hidden; a proof that uses them is
  rejected.
- Submit only the proof: the text that replaces `by sorry` (normally starting with `by`).
  Do not restate the theorem, do not add new top-level declarations, and do not use `sorry`,
  `admit`, `native_decide`, or new axioms.

Tools:
- `check_proof(proof)`: compiles a candidate proof against the problem and returns Lean's
  messages (errors with remaining goals) or PROVED. Use it early and often; the episode ends
  as soon as a proof is accepted. `exact?`, `apply?` and `simp?` inside a candidate return
  suggestions in the messages.
- `search_library(query)`: searches the visible `DiscreteMorse` declarations by name,
  statement and docstring.
- `get_declaration(name)`: shows the source of a visible `DiscreteMorse` declaration, or the
  type of any other constant (e.g. a Mathlib lemma).

Work incrementally: outline the proof with `have` steps closed by `sorry`-free tactics, read the
error messages carefully, and fix one problem at a time. Useful automation: `simp`, `simp_all`,
`omega`, `grind`, `aesop`, `decide`, `positivity`, `linarith`, `exact?`."""

WHOLE_SYSTEM = f"""You are an expert in {LEAN_VERSION} and in discrete Morse theory.
Prove the given theorem of the Lean library `DiscreteMorse`. You may use all of Mathlib and the
library results declared before the theorem (the theorem itself and later results are not
available). Think step by step, then output the complete proof as a single Lean code block that
contains only the proof term or tactic block replacing `by sorry` (starting with `by`). Do not
use `sorry`, `admit`, `native_decide`, or new axioms."""


def context_block(bench: Benchmark, problem: Problem, max_chars: int = 6000) -> str:
    parts, used = [], 0
    structs = [n for n in problem.context if (pr := bench.premise(n)) is not None and pr.kind == "structure"]
    for name in problem.context:
        if any(name.startswith(s + ".") for s in structs):
            continue  # a field of a structure that is shown anyway
        prem = bench.premise(name)
        if prem is None or not prem.source or not bench.allowed(problem, prem):
            continue
        if used + len(prem.source) > max_chars:
            parts.append(f"-- (omitted: {prem.short}; use get_declaration)")
            continue
        parts.append(prem.source)
        used += len(prem.source)
    return "\n\n".join(parts)


def problem_prompt(bench: Benchmark, problem: Problem) -> str:
    lines = [
        f"Prove the theorem `{problem.bench_name}` "
        f"(the library theorem `{problem.name}` in module `{problem.module}`)."
    ]
    if problem.doc:
        lines += ["", "Informal statement (from the library documentation):", problem.doc.strip()]
    ctx = context_block(bench, problem)
    if ctx:
        lines += ["", "Definitions used in the statement:", "```lean", ctx, "```"]
    pre = ""
    if problem.opens:
        pre = "open " + " ".join(problem.opens) + " in\n"
    lines += [
        "",
        "Theorem:",
        "```lean",
        f"{pre}theorem {problem.bench_name} {problem.statement} := by",
        "  sorry",
        "```",
    ]
    return "\n".join(lines)


_BLOCK = re.compile(r"```(?:lean4?|Lean4?)?\s*\n(.*?)```", re.S)


def extract_proof(text: str, problem: Problem | None = None) -> str | None:
    """Extract a proof from a model answer: the last Lean code block, reduced
    to the text after ``:=`` if it restates the theorem."""
    blocks = _BLOCK.findall(text)
    if not blocks:
        return None
    code = blocks[-1].strip()
    if re.match(r"^(open .* in\s*\n)?\s*(theorem|lemma)\s", code):
        depth, i = 0, 0
        while i < len(code):
            c = code[i]
            if c in "([{⟨⦃":
                depth += 1
            elif c in ")]}⟩⦄":
                depth -= 1
            elif depth == 0 and code.startswith(":=", i):
                return code[i + 2 :].strip()
            i += 1
        return None
    return code
