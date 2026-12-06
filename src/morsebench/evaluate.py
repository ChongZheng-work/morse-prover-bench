"""Running a prover over a set of problems."""

from __future__ import annotations

import json
import queue
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .agent import Trajectory
from .problems import Problem
from .verify import Verifier


class VerifierPool:
    """A fixed set of verifiers (each REPL backend is one Lean process)."""

    def __init__(self, make: Callable[[], Verifier], size: int):
        self._q: queue.Queue[Verifier] = queue.Queue()
        self._all = [make() for _ in range(size)]
        for v in self._all:
            self._q.put(v)

    def acquire(self) -> Verifier:
        return self._q.get()

    def release(self, v: Verifier) -> None:
        self._q.put(v)

    def close(self) -> None:
        for v in self._all:
            v.close()


def done_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("error") is None:
            out.add(d["problem_id"])
    return out


def evaluate(
    problems: list[Problem],
    make_prover: Callable[[Verifier], object],
    pool: VerifierPool,
    out: str | Path,
    workers: int = 1,
    resume: bool = True,
    log: Callable[[str], None] = print,
) -> list[Trajectory]:
    """Run ``make_prover(verifier).run(problem)`` for every problem, appending
    one JSON line per trajectory to ``out`` (resumable)."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    skip = done_ids(out) if resume else set()
    todo = [p for p in problems if p.id not in skip]
    if skip:
        log(f"resuming: {len(skip)} done, {len(todo)} to go")
    lock = threading.Lock()
    results: list[Trajectory] = []
    solved = 0

    def task(p: Problem) -> Trajectory:
        v = pool.acquire()
        try:
            return make_prover(v).run(p)  # type: ignore[attr-defined]
        finally:
            pool.release(v)

    with (
        out.open("a" if resume else "w", encoding="utf-8") as f,
        ThreadPoolExecutor(max_workers=workers) as ex,
    ):
        futs = {ex.submit(task, p): p for p in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            try:
                tr = fut.result()
            except Exception as e:  # keep going; record the failure
                tr = Trajectory(p.id, "?", "?", error=f"{type(e).__name__}: {e}", stop="crash")
            d = tr.as_dict()
            d["tier"] = p.tier
            d["module"] = p.module
            with lock:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
                f.flush()
                results.append(tr)
                solved += tr.solved
            log(
                f"[{i}/{len(todo)}] {p.id}: {'SOLVED' if tr.solved else tr.stop or 'failed'}"
                f"  ({solved}/{i} solved)"
            )
    return results
