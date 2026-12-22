"""Verify the thin Apache-2.0 Python client speaks HTTP without importing core engine code."""

from __future__ import annotations

import ast
import importlib.util
import json
import socket
import sys
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

SDK_DIR = Path(__file__).resolve().parents[1] / "sdk" / "python"


def _load_sdk():
    sys.path.insert(0, str(SDK_DIR))
    try:
        spec = importlib.util.spec_from_file_location("unimem_client", SDK_DIR / "unimem_client" / "__init__.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["unimem_client"] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if str(SDK_DIR) in sys.path:
            sys.path.remove(str(SDK_DIR))


def test_thin_python_sdk_has_zero_engine_or_hub_imports():
    for source in (SDK_DIR / "unimem_client").glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in {"unimem", "hub"}, f"thin SDK must stay decoupled: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top not in {"unimem", "hub"}, f"thin SDK must stay decoupled: {node.module}"


def test_thin_python_sdk_remote_calls_send_bearer_and_container_tag_and_block_redirects():
    sdk = _load_sdk()
    recorded: list[tuple[str, str, dict, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return None

        def do_GET(self):
            if self.path.startswith("/v1/learning/capabilities"):
                recorded.append(("GET", self.path, dict(self.headers), {}))
                payload = {"schema": "unimem.learning.v1", "operations": ["capabilities", "outcome"]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())
                return
            if self.path == "/v1/health/redirect":
                recorded.append(("GET", self.path, dict(self.headers), {}))
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:9/leak")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            recorded.append(("POST", self.path, dict(self.headers), body))
            if self.path == "/v1/memory/reflect":
                reply = {"occasion_id": body["occasion_id"], "context": "[fact:1] test", "evidence": []}
            elif self.path == "/v1/learning/outcome":
                reply = {"schema": "unimem.learning.v1", "accepted": True}
            else:
                reply = {"ok": True}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = sdk.RemoteMemoryClient(
        f"http://127.0.0.1:{server.server_port}",
        token="secret-token",
        agent_id="bot-7",
        context={"tenant": "acme"},
        container_tag="fleet-eu",
    )
    try:
        res = client.reflect("recover actuator", occasion_id="occ-1")
        assert res["occasion_id"] == "occ-1"
        out = client.learning.outcome("occ-1", succeeded=True)
        assert out["accepted"] is True
        with pytest.raises(urllib.error.HTTPError) as redirect_error:
            client._send_request(
                "GET",
                f"http://127.0.0.1:{server.server_port}/v1/health/redirect",
                client._headers(content_type=False),
            )
        assert redirect_error.value.code == 302
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    post_reflect = next(r for r in recorded if r[1] == "/v1/memory/reflect")
    assert post_reflect[2]["Authorization"] == "Bearer secret-token"
    assert post_reflect[2]["X-Container-Tag"] == "fleet-eu"
    assert post_reflect[3]["context"] == ["tenant:acme", "agent:bot-7"]


def test_scope_labels_match_the_gateway_and_hub_contract():
    from unimem_client.client import _normalize_scope

    assert _normalize_scope({"tenant": "acme"}, "bot-7") == ["tenant:acme", "agent:bot-7"]
    assert _normalize_scope(["tenant:acme", "agent:old"], "bot-7") == ["tenant:acme", "agent:bot-7"]
    assert _normalize_scope(None, "") == []
    for bad in ({"a:b": "c"}, {"": "x"}, ["no-colon"], "tenant:acme"):
        with pytest.raises(ValueError):
            _normalize_scope(bad, "")


def test_outcome_validates_the_graded_result_before_sending():
    from unimem_client import RemoteMemoryClient

    client = RemoteMemoryClient("http://127.0.0.1:9", agent_id="bot")
    sent = []
    client._request = lambda op, body: sent.append((op, body)) or {"recorded": True}
    assert client.outcome("occ-1", True) is True
    assert client.outcome("occ-1", {"reward": 0.5}) is True
    assert client.outcome("occ-1", {"metrics": {"latency": 3}}) is True
    assert [body for _, body in sent] == [
        {"occasion_id": "occ-1", "succeeded": True, "context": ["agent:bot"]},
        {"occasion_id": "occ-1", "reward": 0.5, "context": ["agent:bot"]},
        {"occasion_id": "occ-1", "metrics": {"latency": 3}, "context": ["agent:bot"]},
    ]
    for bad in ({"reward": 2}, {"reward": True}, {"metrics": {}}, {"metrics": {"x": float("nan")}}, 1, {"a": 1}):
        with pytest.raises(ValueError):
            client.outcome("occ-1", bad)
    with pytest.raises(ValueError):
        client.outcome("", True)


def test_constructor_resource_bounds_are_finite_and_positive():
    _load_sdk()  # installs sys.modules["unimem_client"] for the direct imports below
    from unimem_client import RemoteMemoryClient
    from unimem_client.client import LearningClient

    for timeout in (0, -1, float("nan"), float("inf"), 30.001, 31):
        with pytest.raises(ValueError, match="timeout"):
            RemoteMemoryClient("http://127.0.0.1:9", timeout=timeout)
    assert RemoteMemoryClient("http://127.0.0.1:9").timeout == 30.0
    for limit in (0, -1, True):
        with pytest.raises(ValueError, match="max_response_bytes"):
            RemoteMemoryClient("http://127.0.0.1:9", max_response_bytes=limit)
    client = RemoteMemoryClient("http://127.0.0.1:9")
    for ttl in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="capabilities_ttl"):
            LearningClient(client, capabilities_ttl=ttl)


def test_hostname_connections_reuse_the_validated_dns_answers(monkeypatch):
    sdk = _load_sdk()

    import unimem_client.client as sdk_client

    seen_hosts: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return None

        def do_GET(self):
            seen_hosts.append(self.headers.get("Host", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    resolutions = []
    real_getaddrinfo = socket.getaddrinfo

    def counting_getaddrinfo(host, port, *args, **kwargs):
        resolutions.append(host)
        return real_getaddrinfo(host, port, *args, **kwargs)

    client = sdk.RemoteMemoryClient(f"http://localhost:{server.server_port}")
    try:
        monkeypatch.setattr(sdk_client.socket, "getaddrinfo", counting_getaddrinfo)
        assert client.health_live() == {}
        assert resolutions == ["localhost"]
        assert seen_hosts == [f"localhost:{server.server_port}"]
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_response_body_deadline_does_not_restart_after_a_full_chunk():
    from unimem_client import RemoteMemoryClient

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return None

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(65_537))
            self.end_headers()
            self.wfile.write(b"x" * 65_536)
            self.wfile.flush()
            try:
                time.sleep(1.2)
                self.wfile.write(b"x")
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = RemoteMemoryClient(f"http://127.0.0.1:{server.server_port}", timeout=0.5)
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            client.health_live()
        elapsed = time.monotonic() - started
        assert elapsed < 0.85, f"response deadline restarted after progress: {elapsed:.3f}s"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_oversized_response_discards_the_pooled_connection():
    from unimem_client import RemoteMemoryClient

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return None

        def do_GET(self):
            body = b"x" * 200 if self.path == "/v1/health/live" else b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = RemoteMemoryClient(f"http://127.0.0.1:{server.server_port}", max_response_bytes=100)
        with pytest.raises(ValueError, match="exceeds"):
            client.health_live()
        assert client._conn is None
        client.max_response_bytes = 1024
        assert client.health_ready() == {}
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_total_request_deadline_includes_hostname_resolution(monkeypatch):
    import unimem_client.client as sdk_client
    from unimem_client import RemoteMemoryClient

    real_getaddrinfo = socket.getaddrinfo

    def slow_getaddrinfo(host, port, *args, **kwargs):
        time.sleep(1.2)
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(sdk_client.socket, "getaddrinfo", slow_getaddrinfo)
    client = RemoteMemoryClient("http://localhost:9", timeout=0.5)
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="exceeded timeout"):
        client.health_live()
    elapsed = time.monotonic() - started
    assert elapsed < 0.9, f"DNS resolution was outside the total request deadline: {elapsed:.3f}s"
