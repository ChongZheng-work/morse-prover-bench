import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from morsebench.models import ModelError, make_model
from morsebench.models.anthropic import AnthropicModel, from_anthropic, to_anthropic, with_cache_breakpoints
from morsebench.models.base import Message, ToolCall, ToolSpec, post_json
from morsebench.models.openai_compat import OpenAICompatModel, from_openai, to_openai

CONV = [
    Message("system", "sys"),
    Message("user", "prove it"),
    Message(
        "assistant",
        "trying",
        [
            ToolCall("t1", "check_proof", {"proof": "by simp"}),
            ToolCall("t2", "search_library", {"query": "facet"}),
        ],
    ),
    Message("tool", "STATUS: error", tool_call_id="t1", name="check_proof"),
    Message("tool", "lemma a", tool_call_id="t2", name="search_library"),
    Message("user", "keep going"),
]


def test_to_anthropic_merges_tool_results():
    system, msgs = to_anthropic(CONV)
    assert system == "sys"
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    blocks = msgs[2]["content"]
    assert [b["type"] for b in blocks] == ["tool_result", "tool_result", "text"]
    assert blocks[0]["tool_use_id"] == "t1"
    assert msgs[1]["content"][1] == {
        "type": "tool_use",
        "id": "t1",
        "name": "check_proof",
        "input": {"proof": "by simp"},
    }


def test_anthropic_raw_blocks_round_trip():
    resp = {
        "content": [
            {"type": "thinking", "thinking": "hmm", "signature": "sig"},
            {"type": "text", "text": "call"},
            {"type": "tool_use", "id": "x", "name": "check_proof", "input": {"proof": "by rfl"}},
        ],
        "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3},
        "stop_reason": "tool_use",
    }
    r = from_anthropic(resp)
    assert r.message.content == "call" and r.message.tool_calls[0].arguments == {"proof": "by rfl"}
    assert r.usage.input_tokens == 13 and r.stop_reason == "tool_use"
    _, msgs = to_anthropic([Message("user", "q"), r.message])
    assert msgs[1]["content"][0]["type"] == "thinking"  # preserved verbatim


def test_openai_round_trip():
    msgs = to_openai(CONV)
    assert msgs[2]["tool_calls"][0]["function"] == {
        "name": "check_proof",
        "arguments": json.dumps({"proof": "by simp"}),
    }
    assert msgs[3] == {"role": "tool", "tool_call_id": "t1", "content": "STATUS: error"}
    r = from_openai(
        {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {"name": "check_proof", "arguments": '{"proof": "by omega"}'},
                            },
                            {
                                "id": "c2",
                                "type": "function",
                                "function": {"name": "check_proof", "arguments": "not json"},
                            },
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2},
        }
    )
    assert r.message.tool_calls[0].arguments == {"proof": "by omega"}
    assert r.message.tool_calls[1].arguments == {"_raw": "not json"}
    assert (r.usage.input_tokens, r.usage.output_tokens) == (7, 2)


class _Handler(BaseHTTPRequestHandler):
    calls: list = []
    fail_first = 1

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if len(type(self).calls) <= type(self).fail_first:
            self.send_response(429)
            self.send_header("retry-after", "0")
            self.end_headers()
            self.wfile.write(b'{"error":"rate"}')
            return
        if self.path.endswith("/v1/messages"):
            out = {
                "content": [{"type": "text", "text": "```lean\nby simp\n```"}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
                "stop_reason": "end_turn",
            }
        else:
            out = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr("morsebench.models.base.time.sleep", lambda s: None)
    _Handler.calls = []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_anthropic_http_with_retry(server):
    m = AnthropicModel("claude-test", api_key="k", base_url=server)
    tools = [ToolSpec("check_proof", "d", {"type": "object", "properties": {}})]
    r = m.complete([Message("system", "s"), Message("user", "u")], tools, max_tokens=100)
    assert r.message.content.startswith("```lean")
    assert len(_Handler.calls) == 2  # one 429, then success
    path, headers, body = _Handler.calls[-1]
    assert path == "/v1/messages" and headers["x-api-key"] == "k"
    assert body["system"][0]["text"] == "s" and body["tools"][0]["input_schema"] == {
        "type": "object",
        "properties": {},
    }


def test_openai_compat_http(server):
    m = OpenAICompatModel("prover-7b", server + "/v1", "secret", "local")
    r = m.complete([Message("user", "u")], None, temperature=0.5, max_tokens=50)
    assert r.message.content == "ok"
    path, headers, body = _Handler.calls[-1]
    assert path == "/v1/chat/completions" and headers["authorization"] == "Bearer secret"
    assert body["temperature"] == 0.5


def test_post_json_gives_up_on_client_errors(server):
    class Bad(_Handler):
        def do_POST(self):  # noqa: N802
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"bad request")

    srv = HTTPServer(("127.0.0.1", 0), Bad)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    with pytest.raises(ModelError, match="HTTP 400"):
        post_json(f"http://127.0.0.1:{srv.server_address[1]}/x", {}, {}, retries=3)
    srv.shutdown()


def test_make_model(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ModelError):
        make_model("anthropic:claude-x")
    with pytest.raises(ModelError):
        make_model("nonsense")
    m = make_model("local:goedel-prover@http://gpu:8000/v1")
    assert m.name == "local:goedel-prover" and m.base_url == "http://gpu:8000/v1"
    script = tmp_path / "s.json"
    script.write_text('["hello"]')
    assert make_model(f"mock:{script}").complete([Message("user", "x")]).message.content == "hello"


def test_prompt_cache_breakpoints_do_not_mutate_history():
    raw = [{"type": "thinking", "thinking": "t", "signature": "s"}, {"type": "text", "text": "x"}]
    conv = [
        Message("system", "sys"),
        Message("user", "q"),
        Message("assistant", "x", raw=raw),
        Message("user", "next"),
    ]
    system, msgs = to_anthropic(conv)
    payload = {"model": "m", "system": system, "messages": msgs, "tools": [{"name": "a"}, {"name": "b"}]}
    out = with_cache_breakpoints(payload)
    assert out["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" in out["tools"][-1] and "cache_control" not in out["tools"][0]
    assert out["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    # the stored assistant blocks and the original payload are untouched
    assert all("cache_control" not in b for b in raw)
    assert "cache_control" not in msgs[-1]["content"][-1] and payload["tools"][-1] == {"name": "b"}


def test_anthropic_request_uses_caching(server):
    m = AnthropicModel("claude-test", api_key="k", base_url=server)
    m.complete([Message("system", "s"), Message("user", "u")], None, max_tokens=10)
    body = _Handler.calls[-1][2]
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
