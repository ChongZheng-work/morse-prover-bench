"""Proof search strategies driven by a language model.

* :class:`ToolAgent` — an agentic loop: the model calls tools (compile a
  candidate, search the library, look up declarations) until a proof is
  accepted or the budget runs out.
* :class:`WholeProofProver` — the classic protocol for prover LLMs: sample a
  complete proof, verify, optionally feed the errors back for a few repair
  rounds; pass@k over independent samples.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .models.base import ChatModel, Message, ModelError, Usage
from .problems import Benchmark, Problem
from .prompts import AGENT_SYSTEM, WHOLE_SYSTEM, extract_proof, problem_prompt
from .search import PremiseIndex
from .tools import ToolBox, summarize_call
from .verify import Verifier


@dataclass
class Budget:
    max_turns: int = 24  # model calls per episode (agent) / per sample (whole)
    max_checks: int = 40  # verifier calls per problem
    max_seconds: float = 1800.0  # wall clock per problem
    max_tokens_per_call: int = 8192
    max_total_tokens: int = 2_000_000


@dataclass
class Trajectory:
    problem_id: str
    model: str
    mode: str
    solved: bool = False
    proof: str | None = None
    turns: int = 0
    checks: int = 0
    samples: int = 0
    usage: Usage = field(default_factory=Usage)
    seconds: float = 0.0
    stop: str = ""
    error: str | None = None
    events: list[dict] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)

    def as_dict(self, with_events: bool = True) -> dict:
        d = {
            "problem_id": self.problem_id,
            "model": self.model,
            "mode": self.mode,
            "solved": self.solved,
            "proof": self.proof,
            "turns": self.turns,
            "checks": self.checks,
            "samples": self.samples,
            "input_tokens": self.usage.input_tokens,
            "output_tokens": self.usage.output_tokens,
            "seconds": round(self.seconds, 2),
            "stop": self.stop,
            "error": self.error,
            "statuses": self.statuses,
        }
        if with_events:
            d["events"] = self.events
        return d


def _clip(s: str, n: int = 4000) -> str:
    return s if len(s) <= n else s[:n] + f"... [{len(s) - n} chars]"


class ToolAgent:
    mode = "agent"

    def __init__(
        self,
        model: ChatModel,
        bench: Benchmark,
        verifier: Verifier,
        budget: Budget | None = None,
        temperature: float | None = None,
        index: PremiseIndex | None = None,
    ):
        self.model = model
        self.bench = bench
        self.verifier = verifier
        self.budget = budget or Budget()
        self.temperature = temperature
        self.index = index or PremiseIndex(bench.premises)

    def run(self, problem: Problem) -> Trajectory:
        b = self.budget
        tr = Trajectory(problem.id, self.model.name, self.mode)
        box = ToolBox(self.bench, problem, self.verifier, self.index)
        messages = [Message("system", AGENT_SYSTEM), Message("user", problem_prompt(self.bench, problem))]
        t0 = time.monotonic()
        nudges = 0
        try:
            while True:
                if tr.turns >= b.max_turns:
                    tr.stop = "max_turns"
                    break
                if time.monotonic() - t0 > b.max_seconds:
                    tr.stop = "timeout"
                    break
                if tr.usage.input_tokens + tr.usage.output_tokens > b.max_total_tokens:
                    tr.stop = "max_tokens"
                    break
                resp = self.model.complete(
                    messages, box.specs(), temperature=self.temperature, max_tokens=b.max_tokens_per_call
                )
                tr.turns += 1
                tr.usage += resp.usage
                msg = resp.message
                messages.append(msg)
                tr.events.append(
                    {
                        "type": "assistant",
                        "text": _clip(msg.content, 3000),
                        "tool_calls": [summarize_call(tc) for tc in msg.tool_calls],
                    }
                )
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        if tc.name == "check_proof" and len(box.verdicts) >= b.max_checks:
                            out = "verifier budget exhausted"
                        else:
                            out = box.call(tc)
                        messages.append(Message("tool", out, tool_call_id=tc.id, name=tc.name))
                        tr.events.append({"type": "tool", "name": tc.name, "output": _clip(out)})
                    if box.solved_proof is not None:
                        tr.stop = "proved"
                        break
                    if len(box.verdicts) >= b.max_checks:
                        tr.stop = "max_checks"
                        break
                    continue
                # no tool call: accept a proof written in the answer, or nudge once more
                proof = extract_proof(msg.content, problem)
                if proof is not None and len(box.verdicts) < b.max_checks:
                    out = box.check_proof(proof)
                    tr.events.append({"type": "auto_check", "output": _clip(out)})
                    if box.solved_proof is not None:
                        tr.stop = "proved"
                        break
                    messages.append(
                        Message(
                            "user", "Your proof did not check:\n" + out + "\nFix it (you can use the tools)."
                        )
                    )
                    continue
                nudges += 1
                if nudges > 2:
                    tr.stop = "gave_up"
                    break
                messages.append(
                    Message(
                        "user",
                        "Continue: call `check_proof` with a candidate proof, or use the search tools.",
                    )
                )
        except ModelError as e:
            tr.error = str(e)
            tr.stop = "model_error"
        tr.seconds = time.monotonic() - t0
        tr.checks = len(box.verdicts)
        tr.statuses = [v.status for v in box.verdicts]
        tr.solved = box.solved_proof is not None
        tr.proof = box.solved_proof
        return tr


class WholeProofProver:
    mode = "whole"

    def __init__(
        self,
        model: ChatModel,
        bench: Benchmark,
        verifier: Verifier,
        samples: int = 4,
        repair_rounds: int = 0,
        temperature: float | None = 1.0,
        budget: Budget | None = None,
    ):
        self.model = model
        self.bench = bench
        self.verifier = verifier
        self.samples = samples
        self.repair_rounds = repair_rounds
        self.temperature = temperature
        self.budget = budget or Budget()

    def run(self, problem: Problem) -> Trajectory:
        tr = Trajectory(problem.id, self.model.name, self.mode)
        t0 = time.monotonic()
        prompt = problem_prompt(self.bench, problem)
        try:
            for s in range(self.samples):
                if tr.solved or time.monotonic() - t0 > self.budget.max_seconds:
                    break
                tr.samples += 1
                messages = [Message("system", WHOLE_SYSTEM), Message("user", prompt)]
                for r in range(self.repair_rounds + 1):
                    resp = self.model.complete(
                        messages,
                        None,
                        temperature=self.temperature,
                        max_tokens=self.budget.max_tokens_per_call,
                    )
                    tr.turns += 1
                    tr.usage += resp.usage
                    messages.append(resp.message)
                    proof = extract_proof(resp.message.content, problem)
                    if proof is None:
                        tr.events.append(
                            {
                                "type": "sample",
                                "sample": s,
                                "round": r,
                                "status": "no_proof",
                                "text": _clip(resp.message.content, 1500),
                            }
                        )
                        out = "No Lean code block found. Output the proof in a ```lean block."
                    else:
                        v = self.verifier.verify(problem, proof)
                        tr.checks += 1
                        tr.statuses.append(v.status)
                        tr.events.append(
                            {
                                "type": "sample",
                                "sample": s,
                                "round": r,
                                "status": v.status,
                                "proof": _clip(proof, 3000),
                            }
                        )
                        if v.ok:
                            tr.solved, tr.proof = True, proof
                            break
                        out = v.feedback()
                    if r < self.repair_rounds:
                        messages.append(
                            Message(
                                "user",
                                "The proof failed:\n" + out + "\nFix it and output the corrected proof.",
                            )
                        )
            tr.stop = "proved" if tr.solved else "exhausted"
        except ModelError as e:
            tr.error = str(e)
            tr.stop = "model_error"
        tr.seconds = time.monotonic() - t0
        return tr
