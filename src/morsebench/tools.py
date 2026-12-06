"""Tools exposed to the agent, bound to one problem."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .models.base import ToolCall, ToolSpec
from .problems import Benchmark, Problem, file_header
from .search import PremiseIndex
from .verify import Verdict, Verifier

TOOL_SPECS = [
    ToolSpec(
        "check_proof",
        "Compile a candidate proof of the current theorem. `proof` is the text that replaces "
        "`by sorry`, normally starting with `by`. Returns PROVED, or the Lean errors (with the "
        "remaining goals) and benchmark-check failures.",
        {"type": "object", "properties": {"proof": {"type": "string"}}, "required": ["proof"]},
    ),
    ToolSpec(
        "search_library",
        "Search the DiscreteMorse declarations visible for this problem by keywords "
        "(names, statement symbols, docstrings). Returns names and signatures.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        "get_declaration",
        "Show a declaration: the source code of a visible DiscreteMorse declaration, or the "
        "type of any other constant (e.g. a Mathlib lemma such as `Finset.sum_congr`).",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    ),
]

_IDENT = re.compile(r"^[^\s;#()\[\]{}\"`,]+$")


@dataclass
class ToolBox:
    bench: Benchmark
    problem: Problem
    verifier: Verifier
    index: PremiseIndex
    max_output: int = 6000
    solved_proof: str | None = None
    verdicts: list[Verdict] = field(default_factory=list)

    def specs(self) -> list[ToolSpec]:
        return TOOL_SPECS

    def call(self, tc: ToolCall) -> str:
        try:
            if tc.name == "check_proof":
                return self.check_proof(str(tc.arguments.get("proof", "")))
            if tc.name == "search_library":
                return self.search_library(
                    str(tc.arguments.get("query", "")), int(tc.arguments.get("limit", 8) or 8)
                )
            if tc.name == "get_declaration":
                return self.get_declaration(str(tc.arguments.get("name", "")))
            return f"unknown tool {tc.name!r}; available: check_proof, search_library, get_declaration"
        except Exception as e:  # tools must never crash the episode
            return f"tool error: {type(e).__name__}: {e}"

    # -- tools ----------------------------------------------------------------
    def check_proof(self, proof: str) -> str:
        v = self.verifier.verify(self.problem, proof)
        self.verdicts.append(v)
        if v.ok and self.solved_proof is None:
            self.solved_proof = proof
        return v.feedback(self.max_output)

    def search_library(self, query: str, limit: int = 8) -> str:
        hits = self.index.search(
            query, k=max(1, min(limit, 20)), allow=lambda p: self.bench.allowed(self.problem, p)
        )
        if not hits:
            return "no matching declarations"
        out = []
        for p, _ in hits:
            doc = f"\n  -- {p.doc.strip().splitlines()[0]}" if p.doc else ""
            out.append(f"{p.kind} {p.short}: {' '.join(p.signature.split()[1:])[:400]}{doc}")
        return "\n".join(out)[: self.max_output]

    def get_declaration(self, name: str) -> str:
        name = name.strip().lstrip("@")
        if not name or not _IDENT.match(name) or len(name) > 200:
            return "invalid name"
        prem = self.bench.premise(name) or self.bench.premise("DiscreteMorse." + name)
        if prem is not None:
            if not self.bench.allowed(self.problem, prem):
                return (
                    f"{prem.short} is declared at or after the target theorem and is not "
                    "available for this problem"
                )
            return (prem.source or prem.signature)[: self.max_output]
        if name.startswith("DiscreteMorse.") or name.startswith("bench_"):
            return f"unknown declaration {name}"
        opens = " ".join(self.problem.opens)
        text = file_header() + (f"\nopen {opens} in\n" if opens else "\n") + f"#check @{name}\n"
        run = self.verifier.run_raw(text)
        msgs = [m.text for m in run.messages]
        if not msgs:
            return "no output"
        out = "\n".join(msgs)
        # never reveal hidden library results through elaboration of a mathlib name
        if "DiscreteMorse." in out and any(
            p.name in out and not self.bench.allowed(self.problem, p) for p in self.bench.premises
        ):
            return "not available for this problem"
        return out[: self.max_output]


def summarize_call(tc: ToolCall, limit: int = 2000) -> dict:
    args = json.dumps(tc.arguments, ensure_ascii=False)
    return {"id": tc.id, "name": tc.name, "arguments": args[:limit]}
