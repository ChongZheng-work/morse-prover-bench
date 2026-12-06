"""Benchmark data model and rendering of Lean files."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from .build import allowed as _allowed

HEADER_IMPORTS = ("DiscreteMorse", "MorseBench.Check")


@dataclass(frozen=True)
class Problem:
    id: str
    name: str
    bench_name: str
    module: str
    line: int
    statement: str
    universes: tuple[str, ...]
    opens: tuple[str, ...]
    doc: str | None
    context: tuple[str, ...]
    proof_lines: int
    tier: str
    n_lib_deps: int
    erase_simp: tuple[str, ...] = ()
    options: tuple[tuple[str, str], ...] = ()
    reference_verified: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> Problem:
        return cls(
            id=d["id"],
            name=d["name"],
            bench_name=d["bench_name"],
            module=d["module"],
            line=d["line"],
            statement=d["statement"],
            universes=tuple(d["universes"]),
            opens=tuple(d["opens"]),
            doc=d.get("doc"),
            context=tuple(d.get("context", ())),
            proof_lines=d["proof_lines"],
            tier=d["tier"],
            n_lib_deps=d.get("n_lib_deps", 0),
            erase_simp=tuple(d.get("erase_simp", ())),
            options=tuple(tuple(o) for o in d.get("options", ())),
            reference_verified=d.get("reference_verified", False),
        )

    def as_dict(self) -> dict:
        d = {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.__dict__.items()}
        d["options"] = [list(o) for o in self.options]
        return d

    @property
    def theorem_header(self) -> str:
        """``theorem bench_x <statement>`` as shown to a model."""
        return f"theorem {self.bench_name} {self.statement}"


@dataclass
class Premise:
    name: str
    short: str
    kind: str
    module: str
    line: int
    signature: str
    doc: str | None
    source: str | None
    is_simp: bool = False


@dataclass
class Benchmark:
    """Problems, premises and the module import graph of one benchmark build."""

    root: Path
    problems: list[Problem]
    premises: list[Premise]
    imports: dict[str, list[str]]
    reference: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, root: str | Path = "benchmark") -> Benchmark:
        root = Path(root)
        probs = [Problem.from_dict(d) for d in _read_jsonl(root / "problems.jsonl")]
        prem = [Premise(**d) for d in _read_jsonl(root / "premises.jsonl")]
        imports = json.loads((root / "imports.json").read_text())
        ref_path = root / "reference.jsonl"
        ref = {d["id"]: d["proof"] for d in _read_jsonl(ref_path)} if ref_path.exists() else {}
        return cls(root, probs, prem, imports, ref)

    def get(self, pid: str) -> Problem:
        for p in self.problems:
            if p.id == pid:
                return p
        raise KeyError(pid)

    def premise(self, name: str) -> Premise | None:
        for p in self.premises:
            if p.name == name or p.short == name:
                return p
        return None

    def allowed(self, problem: Problem, premise: Premise) -> bool:
        """Whether ``premise`` is visible under the cutoff of ``problem``."""
        return _allowed(
            {"module": problem.module, "line": problem.line},
            {"module": premise.module, "line": premise.line},
            self.imports,
        )

    def visible_premises(self, problem: Problem) -> list[Premise]:
        return [p for p in self.premises if self.allowed(problem, p)]

    def split(self, name: str, seed: int = 0) -> list[Problem]:
        """Named subsets: ``all``, ``easy``/``medium``/``hard``, ``mini`` (a
        stratified sample of 30 problems), or a module suffix such as
        ``module:OddTheta``."""
        if name == "all":
            return list(self.problems)
        if name in ("easy", "medium", "hard"):
            return [p for p in self.problems if p.tier == name]
        if name.startswith("module:"):
            suffix = name.split(":", 1)[1]
            return [p for p in self.problems if p.module.endswith(suffix)]
        if name == "mini":
            rng = random.Random(seed)
            out = []
            for tier, k in (("easy", 10), ("medium", 10), ("hard", 10)):
                pool = [p for p in self.problems if p.tier == tier]
                out += rng.sample(pool, min(k, len(pool)))
            return sorted(out, key=lambda p: (p.module, p.line))
        raise KeyError(f"unknown split {name!r}")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------------------------------
# Rendering


def file_header() -> str:
    """The import block shared by every generated file (and preloaded by the REPL)."""
    return "\n".join(f"import {m}" for m in HEADER_IMPORTS) + "\n"


def _decl_parts(problem: Problem, proof: str, name: str) -> tuple[str, str]:
    """Split the rendered declaration into ``(head, body)``: the head ends
    exactly where the proof text begins."""
    pre = ""
    if problem.erase_simp:
        pre += "attribute [-simp] " + " ".join(problem.erase_simp) + " in\n"
    if problem.opens:
        pre += "open " + " ".join(problem.opens) + " in\n"
    for opt, val in problem.options:
        pre += f"set_option {opt} {val} in\n"
    if _no_assign(proof):  # pattern matching / structure instance `where`
        body = "\n".join(x for x in proof.splitlines() if x.strip())
        if body.lstrip().startswith("where"):
            return f"{pre}theorem {name} {problem.statement} ", body.lstrip() + "\n"
        return f"{pre}theorem {name} {problem.statement}\n", body + "\n"
    return f"{pre}theorem {name} {problem.statement} := ", proof.strip() + "\n"


def render_decl(problem: Problem, proof: str, name: str | None = None) -> str:
    """The theorem declaration for ``problem`` with the given proof (the text
    after ``:=``, usually starting with ``by``)."""
    head, body = _decl_parts(problem, proof, name or problem.bench_name)
    return head + body


def _no_assign(proof: str) -> bool:
    p = proof.lstrip()
    return p.startswith("|") or p.startswith("where ") or p.startswith("where\n")


def render_check(problem: Problem, name: str | None = None) -> str:
    return f"#bench_check {name or problem.bench_name} against {problem.name}\n"


@dataclass
class Span:
    """Where one rendered item sits in a file (1-based, inclusive lines)."""

    key: str
    problem: Problem
    name: str
    decl_start: int
    proof_start: int
    end: int
    proof_col: int = 0


def render_file(items: list[tuple[str, Problem, str, str]]) -> tuple[str, list[Span]]:
    """Render several ``(key, problem, decl_name, proof)`` items into one file.

    Returns the text and, for every item, the span of its declaration so that
    messages can be attributed back to items.
    """
    universes = {u for _, p, _, _ in items for u in p.universes}
    text = file_header()
    if universes:
        text += "\nuniverse " + " ".join(sorted(universes)) + "\n"
    spans = []
    for key, prob, name, proof in items:
        text += "\n"
        start = text.count("\n") + 1
        head, body = _decl_parts(prob, proof, name)
        decl = head + body
        proof_start = start + head.count("\n")
        text += decl + render_check(prob, name)
        proof_col = len(head.split("\n")[-1])
        spans.append(Span(key, prob, name, start, proof_start, text.count("\n"), proof_col))
    return text, spans
