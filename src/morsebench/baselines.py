"""Non-LLM baselines."""

from __future__ import annotations

import time

from .agent import Trajectory
from .problems import Problem
from .verify import Verifier

HAMMER_TACTICS = ("rfl", "decide", "simp", "simp_all", "omega", "tauto", "aesop", "grind", "exact?")


class Hammer:
    """Try each automation tactic on its own. The problem counts as solved if
    any of them yields an accepted proof (``exact?`` finding the hidden target
    lemma is correctly rejected by the cutoff check)."""

    mode = "hammer"

    def __init__(
        self, verifier: Verifier, tactics: tuple[str, ...] = HAMMER_TACTICS, stop_at_first: bool = False
    ):
        self.verifier = verifier
        self.tactics = tactics
        self.stop_at_first = stop_at_first
        self.model = type("M", (), {"name": "hammer"})()

    def run(self, problem: Problem) -> Trajectory:
        tr = Trajectory(problem.id, "hammer", self.mode)
        t0 = time.monotonic()
        for tac in self.tactics:
            v = self.verifier.verify(problem, f"by\n  {tac}")
            tr.checks += 1
            tr.statuses.append(v.status)
            tr.events.append(
                {"type": "tactic", "tactic": tac, "status": v.status, "seconds": round(v.seconds, 3)}
            )
            if v.ok and not tr.solved:
                tr.solved, tr.proof = True, f"by\n  {tac}"
                if self.stop_at_first:
                    break
        tr.stop = "proved" if tr.solved else "exhausted"
        tr.seconds = time.monotonic() - t0
        return tr
