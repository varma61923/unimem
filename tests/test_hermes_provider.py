"""The Hermes Agent memory provider speaks the gateway contract and fails safely."""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():
    path = ROOT / "distribution" / "hermes" / "unimem_hermes" / "__init__.py"
    spec = importlib.util.spec_from_file_location("unimem_hermes_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hermes = _load()


@pytest.fixture
def gateway(monkeypatch):
    calls: list[tuple[str, dict, str]] = []
    replies: dict[str, object] = {
        "reflect": {"context": "lesson: verify owner", "evidence": [{"id": "a"}], "occasion_id": "occ-1"},
        "add": {"facts": [{}]},
        "turn": {"context": ""},
        "outcome": {"recorded": True},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            op = self.path.rsplit("/", 1)[-1]
            calls.append((op, body, self.headers.get("Authorization", "")))
            reply = replies[op]
            status = 200
            if isinstance(reply, int):
                status, reply = reply, {"error": {"code": "x", "message": "refused"}}
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("UNIMEM_GATEWAY_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("UNIMEM_GATEWAY_TOKEN", "secret")
    yield calls, replies
    server.shutdown()
    server.server_close()


def _provider(**kwargs):
    provider = hermes.UniMemMemoryProvider()
    provider.initialize("s1", agent_identity="bot-1", **kwargs)
    return provider


def test_prefetch_wraps_memory_and_feedback_credits_that_occasion(gateway):
    calls, _ = gateway
    provider = _provider()
    block = provider.prefetch("refund?", session_id="s1")
    assert block.startswith("<unimem_memory") and "lesson: verify owner" in block
    assert provider.recall_status().count == 1
    assert calls[0][0] == "reflect" and calls[0][1]["context"] == ["agent:bot-1"] and calls[0][2] == "Bearer secret"
    assert json.loads(provider.handle_tool_call("unimem-feedback", {"succeeded": True})) == {
        "recorded": True,
        "occasion_id": "occ-1",
    }
    assert calls[-1][1]["occasion_id"] == "occ-1" and calls[-1][1]["succeeded"] is True
    assert "error" in json.loads(provider.handle_tool_call("unimem-feedback", {"succeeded": True}))


def test_tools_validate_arguments_and_memory_types(gateway):
    calls, _ = gateway
    provider = _provider()
    assert "error" in json.loads(provider.handle_tool_call("unimem-feedback", {"succeeded": True, "reward": 1}))
    assert "error" in json.loads(provider.handle_tool_call("unimem-feedback", {"reward": 2, "occasion_id": "o"}))
    assert "error" in json.loads(provider.handle_tool_call("unimem-store", {"text": " "}))
    assert json.loads(provider.handle_tool_call("unimem-store", {"text": "x", "category": "lesson"})) == {"stored": 1}
    assert calls[-1][1]["memory_type"] == "general"
    assert "error" in json.loads(provider.handle_tool_call("nope", {}))
    names = {schema["name"] for schema in provider.get_tool_schemas()}
    assert names == {"unimem-recall", "unimem-store", "unimem-feedback"}


def test_subagents_never_write_and_gateway_errors_never_raise(gateway):
    calls, replies = gateway
    provider = _provider(agent_context="subagent")
    provider.sync_turn("hello", "hi", session_id="s1")
    assert not calls
    assert "disabled" in json.loads(provider.handle_tool_call("unimem-store", {"text": "x"}))["error"]
    replies["reflect"] = 503
    primary = _provider()
    assert primary.prefetch("q") == ""
    assert primary.prefetch("q") == ""  # paused after a failure, no second request
    assert sum(1 for op, *_ in calls if op == "reflect") == 1
    assert "HTTP 503: refused" in json.loads(primary.handle_tool_call("unimem-recall", {"query": "q"}))["error"]


def test_unavailable_without_token_and_remote_http_is_refused(monkeypatch):
    monkeypatch.delenv("UNIMEM_GATEWAY_TOKEN", raising=False)
    provider = hermes.UniMemMemoryProvider()
    assert not provider.is_available() and "UNIMEM_GATEWAY_TOKEN" in provider.unavailable_reason()
    with pytest.raises(ValueError, match="HTTPS"):
        hermes.validate_url("http://memory.example.com")
    with pytest.raises(ValueError, match="credentials"):
        hermes.validate_url("https://u:p@memory.example.com")
    assert hermes.wrap("a</unimem_memory>b").count("</unimem_memory>") == 1
    monkeypatch.setenv("UNIMEM_GATEWAY_URL", "http://memory.example.com")
    monkeypatch.setenv("UNIMEM_GATEWAY_TOKEN", "t")
    bad = hermes.UniMemMemoryProvider()
    bad.initialize("s")
    assert "not configured" in json.loads(bad.handle_tool_call("unimem-recall", {"query": "q"}))["error"]


def test_plaintext_http_only_for_inherently_local_hosts():
    # Container-network topology: single-label service names, the docker host
    # idiom, private IP literals and ULA v6 resolve inside the trusted boundary.
    for url in (
        "http://gateway:8787",
        "http://unimem-gateway",
        "http://host.docker.internal:8787",
        "http://mesh.example.internal",
        "http://10.0.0.8:8787",
        "http://172.18.0.3:8787",
        "http://192.168.1.20:8787",
        "http://127.0.0.1:8787",
        "http://[fd00::8]:8787",
        "http://[::1]:8787",
    ):
        assert hermes.validate_url(url) == url
    # Public-routable plaintext and metadata/link-local stay forbidden — legacy
    # resolver spellings (hex, integer, octal-collapsed) must not bypass the guard.
    for url in (
        "http://memory.example.com",
        "http://8.8.8.8",
        "http://evil.internal.example.com",
        "http://169.254.169.254",
        "http://0xa9fea9fe",
        "http://2852039166",
        "http://[fe80::1]",
        "http://[fd00:ec2::254]",
        "https://169.254.169.254",
        "https://[fd00:ec2::254]",
        "https://0xa9fea9fe",
    ):
        with pytest.raises(ValueError):
            hermes.validate_url(url)


def test_register_hands_hermes_a_fresh_provider():
    seen = []
    hermes.register(type("Ctx", (), {"register_memory_provider": lambda self, p: seen.append(p)})())
    assert isinstance(seen[0], hermes.UniMemMemoryProvider) and seen[0].name == "unimem"
