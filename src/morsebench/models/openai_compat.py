"""OpenAI-compatible Chat Completions (OpenAI, DeepSeek, OpenRouter, vLLM, SGLang, ...)."""

from __future__ import annotations

import json

from .base import Message, ModelResponse, ToolCall, Usage, post_json


def to_openai(messages: list[Message]) -> list[dict]:
    out = []
    for m in messages:
        if m.role == "assistant":
            d: dict = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                d["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    }
                    for tc in m.tool_calls
                ]
            out.append(d)
        elif m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        else:
            out.append({"role": m.role, "content": m.content})
    return out


def from_openai(resp: dict) -> ModelResponse:
    choice = resp["choices"][0]
    msg = choice["message"]
    calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {"_raw": fn.get("arguments")}
        calls.append(
            ToolCall(tc.get("id", ""), fn.get("name", ""), args if isinstance(args, dict) else {"_raw": args})
        )
    usage = resp.get("usage") or {}
    return ModelResponse(
        Message("assistant", msg.get("content") or "", calls),
        Usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)),
        choice.get("finish_reason") or "",
    )


class OpenAICompatModel:
    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None,
        label: str = "openai",
        extra_body: dict | None = None,
    ):
        self.model = model
        self.name = f"{label}:{model}"
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.extra_body = extra_body or {}

    def complete(self, messages, tools=None, *, temperature=None, max_tokens=4096):
        payload: dict = {
            "model": self.model,
            "messages": to_openai(messages),
            "max_tokens": max_tokens,
            **self.extra_body,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in tools
            ]
        headers = {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        resp = post_json(f"{self.base_url}/chat/completions", payload, headers)
        return from_openai(resp)
