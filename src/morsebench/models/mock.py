"""Deterministic models for tests and dry runs."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from .base import Message, ModelResponse, ToolCall, ToolSpec, Usage


class ScriptedModel:
    """Replays a fixed list of assistant turns.

    Each turn is either a string (plain text) or a dict
    ``{"content": str, "tool_calls": [{"name": ..., "arguments": {...}}]}``.
    When the script runs out, the model answers with an empty message.
    """

    def __init__(self, turns: list, name: str = "mock:scripted"):
        self.turns = list(turns)
        self.name = name
        self.seen: list[list[Message]] = []

    @classmethod
    def from_file(cls, path: str | Path) -> ScriptedModel:
        return cls(json.loads(Path(path).read_text()), name=f"mock:{Path(path).name}")

    def complete(self, messages, tools=None, *, temperature=None, max_tokens=4096):
        self.seen.append(list(messages))
        turn = self.turns.pop(0) if self.turns else ""
        if isinstance(turn, str):
            msg = Message("assistant", turn)
        else:
            calls = [
                ToolCall(f"call_{len(self.seen)}_{i}", c["name"], c.get("arguments", {}))
                for i, c in enumerate(turn.get("tool_calls", []))
            ]
            msg = Message("assistant", turn.get("content", ""), calls)
        return ModelResponse(
            msg, Usage(sum(len(m.content) for m in messages) // 4, len(msg.content) // 4), "end_turn"
        )


class FunctionModel:
    """A model given by a Python function of the conversation (for tests and
    simple policies, e.g. a tactic-enumeration "model")."""

    def __init__(
        self, fn: Callable[[list[Message], list[ToolSpec] | None], Message], name: str = "mock:function"
    ):
        self.fn = fn
        self.name = name

    def complete(self, messages, tools=None, *, temperature=None, max_tokens=4096):
        return ModelResponse(self.fn(messages, tools), Usage(), "end_turn")
