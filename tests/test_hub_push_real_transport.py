"""Push paths run against a REAL streamable-http MCP transport.

The unit suites monkeypatch `_call_tool`, so the shared-session machinery in
`_push_batch` was never exercised end-to-end: the anyio task group inside the
real MCP transport was entered in a gather worker but exited in the batch task,
killing every production `unimem sync --push` with "Attempted to exit cancel
scope in a different task than it was entered in". Only a live deployment
surfaced it. These tests pin the wire path so it cannot regress silently.
"""

import asyncio
import contextlib
import socket
import threading
import time
from collections.abc import Iterator

import pytest

pytest.importorskip("mcp")
uvicorn = pytest.importorskip("uvicorn")

from unimem import frontmatter, hub_client, paths  # noqa: E402


def _write_active_lesson(ldir: str, name: str, desc: str, when: str, rule: str) -> None:
    fm = {
        "name": name,
        "description": desc,
        "agent_type": "general",
        "domain": "testing",
        "importance": 3,
        "importance_rationale": "test",
        "importance_history": [],
        "applies_when": when,
        "do_not_apply_when": "never",
        "uses": 0,
        "last_hit": "NEVER",
        "source_traces": [],
        "source_episodes": [],
        "hub_trace_id": None,
        "status": "active",
        "tags": [],
        "scopes": [],
    }
    frontmatter.write(f"{ldir}/{name}.md", fm, f"## Rule\n{rule}\n")


@contextlib.contextmanager
def real_mcp_server() -> Iterator[str]:
    """A minimal but genuine MCP server: real streamable-http transport, real
    task groups, real session negotiation — the exact wire shape the hub serves.
    """
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="push-regression-double")
    contributed: list[dict] = []

    @server.tool()
    async def contribute_trace(
        title: str,
        context_text: str = "",
        rationale: str = "",
        tags: list | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        contributed.append({"title": title})
        return {"id": f"trace-{len(contributed)}", "quarantined": False}

    app = server.streamable_http_app()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        config = uvicorn.Config(app, log_level="critical", access_log=False)
        server_instance = uvicorn.Server(config)
        worker = threading.Thread(target=server_instance.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        deadline = time.monotonic() + 10
        try:
            while not server_instance.started:
                assert worker.is_alive(), "MCP double exited during startup"
                assert time.monotonic() < deadline, "MCP double did not start"
                time.sleep(0.01)
            yield f"http://127.0.0.1:{port}/mcp", contributed
        finally:
            server_instance.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive(), "MCP double did not settle"


def test_push_active_lessons_survives_the_real_transport(tmp_path):
    """The batch push completes cleanly over the real transport: no cancel-scope
    violation at teardown, results stamped, and the server saw the contribution.
    """
    ldir = paths.lessons_dir(str(tmp_path))
    import os

    os.makedirs(ldir, exist_ok=True)
    _write_active_lesson(ldir, "lesson_wire", "wire test", "always", "exercise the wire")

    with real_mcp_server() as (url, contributed):
        results = asyncio.run(hub_client.push_active_lessons(url, "key", str(tmp_path)))

    assert len(results) == 1
    assert results[0].error is None, f"push failed over the real transport: {results[0].error}"
    assert results[0].hub_trace_id == "trace-1"
    assert len(contributed) == 1


def test_push_batch_with_several_files_closes_the_transport_cleanly(tmp_path):
    """Concurrency is what forced the worker-task/session-owner mismatch: with
    multiple files the gather workers share one session whose transport must
    still exit in the batch task that opened it.
    """
    ldir = paths.lessons_dir(str(tmp_path))
    import os

    os.makedirs(ldir, exist_ok=True)
    for i in range(6):
        _write_active_lesson(ldir, f"lesson_wire_{i}", f"wire {i}", "always", f"rule {i}")

    with real_mcp_server() as (url, contributed):
        results = asyncio.run(hub_client.push_active_lessons(url, "key", str(tmp_path)))

    errors = [r.error for r in results if r.error]
    assert not errors, f"errors over the real transport: {errors}"
    assert len(contributed) == 6
