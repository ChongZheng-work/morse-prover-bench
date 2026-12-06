"""Provider-neutral chat types and the model interface."""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolSpec:
    """A tool the model may call (JSON-schema parameters)."""

    name: str
    description: str
    parameters: dict


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class Message:
    """One chat message.

    ``raw`` keeps the provider's own representation of an assistant turn (for
    example Anthropic thinking blocks), so that a conversation can be sent
    back to the same provider without loss.
    """

    role: str  # "system" | "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None
    raw: Any = None

    def as_dict(self) -> dict:
        d: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            d["tool_calls"] = [tc.__dict__ for tc in self.tool_calls]
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        if self.name:
            d["name"] = self.name
        return d


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __iadd__(self, other: Usage) -> Usage:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        return self


@dataclass
class ModelResponse:
    message: Message
    usage: Usage
    stop_reason: str = ""


class ChatModel(Protocol):
    name: str

    def complete(
        self,
        messages: list[Message],
        tools: list[ToolSpec] | None = None,
        *,
        temperature: float | None = None,
        max_tokens: int = 4096,
    ) -> ModelResponse: ...


class ModelError(RuntimeError):
    pass


def post_json(
    url: str,
    payload: dict,
    headers: dict[str, str],
    timeout: float = 600.0,
    retries: int = 6,
) -> dict:
    """POST JSON with exponential backoff on rate limits, server errors and
    network failures. Uses only the standard library."""
    data = json.dumps(payload).encode()
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url, data=data, method="POST", headers={"content-type": "application/json", **headers}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code in (408, 409, 425, 429, 500, 502, 503, 504, 529) and attempt < retries:
                retry_after = e.headers.get("retry-after")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else 2**attempt
                time.sleep(delay + random.random())
                last = ModelError(f"HTTP {e.code}: {body[:500]}")
                continue
            raise ModelError(f"HTTP {e.code} from {url}: {body[:2000]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt < retries:
                time.sleep(2**attempt + random.random())
                continue
            raise ModelError(f"request to {url} failed: {e}") from e
    raise ModelError(f"request to {url} failed: {last}")


def require_env(var: str) -> str:
    val = os.environ.get(var)
    if not val:
        raise ModelError(f"environment variable {var} is not set")
    return val
