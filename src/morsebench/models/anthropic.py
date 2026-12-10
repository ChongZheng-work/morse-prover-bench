"""Anthropic Messages API (tool use, optional extended thinking)."""

from __future__ import annotations

import os

from .base import Message, ModelResponse, ToolCall, ToolSpec, Usage, post_json, require_env


def to_anthropic(messages: list[Message]) -> tuple[str, list[dict]]:
    """Convert neutral messages to (system, messages) for the Messages API.
    Consecutive tool results are merged into one user turn, as the API requires."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    out: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        if m.role == "assistant":
            if m.raw is not None and isinstance(m.raw, list):
                content = m.raw
            else:
                content = []
                if m.content:
                    content.append({"type": "text", "text": m.content})
                for tc in m.tool_calls:
                    content.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments})
            out.append({"role": "assistant", "content": content})
        elif m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}
            if (
                out
                and out[-1]["role"] == "user"
                and isinstance(out[-1]["content"], list)
                and out[-1]["content"]
                and out[-1]["content"][0].get("type") == "tool_result"
            ):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        else:  # user
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append({"type": "text", "text": m.content})
            else:
                out.append({"role": "user", "content": [{"type": "text", "text": m.content}]})
    return system, out


CACHEABLE = ("text", "tool_result", "tool_use", "image", "document")


def with_cache_breakpoints(payload: dict) -> dict:
    """Mark the prompt prefix for Anthropic prompt caching.

    An agent episode resends the whole conversation every turn, so caching
    the prefix cuts the cost of repeated input tokens sharply. Breakpoints go
    on the system prompt, the last tool definition, and the last content block
    of the conversation (3 of the 4 allowed). Blocks are copied, never mutated,
    because assistant turns are stored verbatim for later requests.
    """
    eph = {"type": "ephemeral"}
    out = dict(payload)
    if isinstance(out.get("system"), str) and out["system"]:
        out["system"] = [{"type": "text", "text": out["system"], "cache_control": eph}]
    if out.get("tools"):
        out["tools"] = out["tools"][:-1] + [{**out["tools"][-1], "cache_control": eph}]
    msgs = out.get("messages") or []
    if msgs and isinstance(msgs[-1].get("content"), list) and msgs[-1]["content"]:
        last = msgs[-1]
        blocks = list(last["content"])
        if blocks[-1].get("type") in CACHEABLE:
            blocks[-1] = {**blocks[-1], "cache_control": eph}
            out["messages"] = msgs[:-1] + [{**last, "content": blocks}]
    return out


def from_anthropic(resp: dict) -> ModelResponse:
    text, calls = [], []
    for block in resp.get("content", []):
        if block.get("type") == "text":
            text.append(block["text"])
        elif block.get("type") == "tool_use":
            calls.append(ToolCall(block["id"], block["name"], block.get("input") or {}))
    usage = resp.get("usage", {})
    msg = Message("assistant", "\n".join(text), calls, raw=resp.get("content"))
    return ModelResponse(
        msg,
        Usage(
            usage.get("input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0)
            + usage.get("cache_creation_input_tokens", 0),
            usage.get("output_tokens", 0),
        ),
        resp.get("stop_reason", ""),
    )


class AnthropicModel:
    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        thinking_budget: int = 0,
        prompt_caching: bool = True,
    ):
        self.model = model
        self.prompt_caching = prompt_caching
        self.name = f"anthropic:{model}"
        self.api_key = api_key or require_env("ANTHROPIC_API_KEY")
        self.base_url = (
            base_url or os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com"
        ).rstrip("/")
        self.thinking_budget = thinking_budget

    def complete(self, messages, tools=None, *, temperature=None, max_tokens=4096):
        system, msgs = to_anthropic(messages)
        payload: dict = {"model": self.model, "max_tokens": max_tokens, "messages": msgs}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools
            ]
        if self.thinking_budget:
            payload["thinking"] = {"type": "enabled", "budget_tokens": self.thinking_budget}
            payload["max_tokens"] = max(max_tokens, self.thinking_budget + 1024)
        elif temperature is not None:
            payload["temperature"] = temperature
        if self.prompt_caching:
            payload = with_cache_breakpoints(payload)
        resp = post_json(
            f"{self.base_url}/v1/messages",
            payload,
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
        )
        return from_anthropic(resp)


__all__ = ["AnthropicModel", "ToolSpec", "from_anthropic", "to_anthropic", "with_cache_breakpoints"]
