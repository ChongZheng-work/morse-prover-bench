from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from morsebench.lean import Message
from morsebench.problems import Benchmark
from morsebench.verify import Verdict

ROOT = Path(__file__).resolve().parents[1]
LEAN = ROOT / "lean"


@pytest.fixture(scope="session")
def bench() -> Benchmark:
    return Benchmark.load(ROOT / "benchmark")


class FakeVerifier:
    """Accepts exactly the proofs in ``accept``; everything else gets a Lean-like error."""

    def __init__(self, accept: set[str] | None = None):
        self.accept = {a.strip() for a in (accept or set())}
        self.calls: list[str] = []

    def verify(self, problem, proof):
        self.calls.append(proof)
        if proof.strip() in self.accept:
            return Verdict("proved")
        return Verdict("error", [Message("error", 1, 2, 1, 6, "unsolved goals\n⊢ False")])

    def run_raw(self, text):
        from morsebench.lean import RunResult

        return RunResult([Message("information", 3, 0, 3, 6, "Nat.succ_le : n.succ ≤ m ↔ n < m")])

    def close(self):
        pass


@pytest.fixture
def fake_verifier():
    return FakeVerifier


def lean_available() -> bool:
    return (shutil.which("lake") is not None or (Path.home() / ".elan/bin/lake").exists()) and (
        LEAN / ".lake" / "build" / "lib" / "lean" / "MorseBench" / "Check.olean"
    ).exists()


requires_lean = pytest.mark.skipif(not lean_available(), reason="Lean project not built")
