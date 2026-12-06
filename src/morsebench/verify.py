"""Verification of candidate proofs."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field

from .lean import LeanCLI, LeanREPL, Message, RunResult
from .problems import Problem, Span, file_header, render_file
from .sanitize import screen

STATUSES = (
    "proved",  # accepted by #bench_check
    "rejected",  # failed the lexical screen
    "error",  # Lean errors (the proof does not compile)
    "statement",  # compiles, but the statement was changed
    "axioms",  # depends on sorry / non-standard axioms
    "forbidden",  # uses a constant beyond the cutoff
    "extra_decls",  # declared something besides the solution
    "timeout",
    "internal",  # harness problem (no verdict found)
)


@dataclass
class Verdict:
    status: str
    messages: list[Message] = field(default_factory=list)
    check: dict | None = None
    reasons: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "proved"

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "messages": [m.as_dict() for m in self.messages],
            "check": self.check,
            "reasons": self.reasons,
            "seconds": round(self.seconds, 3),
        }

    def feedback(self, max_chars: int = 6000) -> str:
        """Human/LLM-readable summary used as tool output."""
        if self.status == "proved":
            return "PROVED: the proof compiles and passes all benchmark checks."
        parts = [f"STATUS: {self.status}"]
        parts += [f"- {r}" for r in self.reasons]
        for m in self.messages:
            if m.severity == "information" and m.text.startswith("BENCH_RESULT"):
                continue
            parts.append(f"[{m.severity}] proof line {m.line}, col {m.column}:\n{m.text}")
        out = "\n".join(parts)
        if len(out) > max_chars:
            out = out[:max_chars] + "\n... (truncated)"
        return out


def verdict_for_span(run: RunResult, span: Span, proof_offset: int = 0) -> Verdict:
    """Extract the verdict of one rendered item from a run.

    Message lines are rebased so that line 1 is the first line of the proof.
    """
    if run.timed_out:
        return Verdict("timeout", seconds=run.seconds, reasons=["Lean timed out"])
    msgs = [m for m in run.messages if span.decl_start <= m.line <= span.end]
    check = None
    rest = []
    for m in msgs:
        if m.severity == "information" and m.text.startswith("BENCH_RESULT "):
            try:
                check = json.loads(m.text[len("BENCH_RESULT ") :])
            except json.JSONDecodeError:
                pass
        else:
            rest.append(m)

    def col(line: int, c: int) -> int:
        """Columns on the first proof line are counted from the start of the proof."""
        return c - span.proof_col if line == span.proof_start and c >= span.proof_col else c

    rebased = [
        Message(
            m.severity,
            m.line - span.proof_start + 1,
            col(m.line, m.column),
            m.end_line - span.proof_start + 1,
            col(m.end_line, m.end_column),
            m.text,
        )
        for m in rest
    ]
    errors = [m for m in rebased if m.severity == "error"]
    if check is None:
        status = "error" if errors else "internal"
        return Verdict(status, rebased, None, ["no checker verdict"], run.seconds)
    reasons = []
    if errors:
        status = "error"
    elif not check.get("found", True) or check.get("error"):
        status = "error"
        reasons.append(check.get("error") or "solution not found")
    elif not check["statementOk"]:
        status = "statement"
        reasons.append("the elaborated statement differs from the problem statement")
    elif check["badAxioms"]:
        status = "axioms"
        reasons.append("depends on non-standard axioms: " + ", ".join(check["badAxioms"]))
    elif check["forbidden"]:
        status = "forbidden"
        reasons.append(
            "uses library results that are not available for this problem "
            "(declared at or after the target): " + ", ".join(check["forbidden"])
        )
    elif check["extraDecls"]:
        status = "extra_decls"
        reasons.append("declares extra constants: " + ", ".join(check["extraDecls"]))
    elif check["ok"]:
        status = "proved"
    else:
        status = "internal"
    return Verdict(status, rebased, check, reasons, run.seconds)


class Verifier:
    """Check proofs of benchmark problems, with result caching.

    ``backend`` is ``"cli"`` (a fresh Lean process per check) or ``"repl"``
    (a persistent REPL with the imports preloaded).
    """

    def __init__(self, project: str, backend: str = "cli", timeout: float = 300.0):
        self.project = project
        self.timeout = timeout
        if backend == "repl":
            self.lean = LeanREPL(project, file_header(), timeout=timeout)
        elif backend == "cli":
            self.lean = LeanCLI(project, timeout=timeout)
        else:
            raise ValueError(f"unknown backend {backend!r}")
        self._cache: dict[str, Verdict] = {}
        self._lock = threading.Lock()
        self.calls = 0

    def verify(self, problem: Problem, proof: str) -> Verdict:
        reasons = screen(proof)
        if reasons:
            return Verdict("rejected", reasons=reasons)
        text, spans = render_file([(problem.id, problem, problem.bench_name, proof)])
        key = hashlib.sha256(text.encode()).hexdigest()
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        run = self.lean.run(text, self.timeout)
        self.calls += 1
        v = verdict_for_span(run, spans[0])
        with self._lock:
            self._cache[key] = v
        return v

    def run_raw(self, text: str) -> RunResult:
        """Run arbitrary Lean text (must start with the standard header)."""
        return self.lean.run(text, self.timeout)

    def close(self) -> None:
        self.lean.close()
