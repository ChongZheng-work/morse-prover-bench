"""Model backends.

``make_model`` turns a short spec into a model:

=================================  ===============================================
``anthropic:<model>``              Anthropic Messages API (``ANTHROPIC_API_KEY``)
``openai:<model>``                 OpenAI (``OPENAI_API_KEY``, ``OPENAI_BASE_URL``)
``deepseek:<model>``               DeepSeek (``DEEPSEEK_API_KEY``)
``openrouter:<vendor/model>``      OpenRouter (``OPENROUTER_API_KEY``)
``local:<model>@<base_url>``       any OpenAI-compatible server, e.g. vLLM serving
                                   DeepSeek-Prover / Kimina-Prover / Goedel-Prover
``mock:<script.json>``             replay a scripted conversation
=================================  ===============================================
"""

from __future__ import annotations

import os

from .anthropic import AnthropicModel
from .base import ChatModel, Message, ModelError, ModelResponse, ToolCall, ToolSpec, Usage
from .mock import FunctionModel, ScriptedModel
from .openai_compat import OpenAICompatModel

__all__ = [
    "AnthropicModel",
    "ChatModel",
    "FunctionModel",
    "Message",
    "ModelError",
    "ModelResponse",
    "OpenAICompatModel",
    "ScriptedModel",
    "ToolCall",
    "ToolSpec",
    "Usage",
    "make_model",
]


def make_model(spec: str, thinking_budget: int = 0) -> ChatModel:
    provider, _, model = spec.partition(":")
    if not model:
        raise ModelError(f"model spec must look like provider:model, got {spec!r}")
    if provider == "anthropic":
        return AnthropicModel(model, thinking_budget=thinking_budget)
    if provider == "openai":
        return OpenAICompatModel(
            model,
            os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            os.environ.get("OPENAI_API_KEY"),
            "openai",
        )
    if provider == "deepseek":
        return OpenAICompatModel(
            model, "https://api.deepseek.com", os.environ.get("DEEPSEEK_API_KEY"), "deepseek"
        )
    if provider == "openrouter":
        return OpenAICompatModel(
            model, "https://openrouter.ai/api/v1", os.environ.get("OPENROUTER_API_KEY"), "openrouter"
        )
    if provider == "local":
        name, _, url = model.partition("@")
        return OpenAICompatModel(
            name, url or "http://localhost:8000/v1", os.environ.get("LOCAL_API_KEY"), "local"
        )
    if provider == "mock":
        return ScriptedModel.from_file(model)
    raise ModelError(f"unknown provider {provider!r}")
