"""Authenticated, store-scoped command access for the browser console.

The CLI remains the canonical implementation. This adapter deliberately invokes
that same entry point instead of maintaining a second UI-only command graph, so
new command behavior and validation stay in one place. Process-lifecycle commands
are catalogued for discoverability but cannot be launched inside a running gateway.
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

MAX_ARGS = 256
MAX_OUTPUT_CHARS = 200_000
_SUBPROCESS_TIMEOUT_SECONDS = 60.0
_PATH_ATTRS = frozenset(
    {
        "file",
        "path",
        "source",
        "sources",
        "output",
        "out",
        "input",
        "db",
        "db_path",
        "database",
        "export_path",
        "import_path",
        "payload",
        "headers",
        "events",
        "telemetry",
        "signing_key",
        "out_json",
        "out_md",
        "schedule",
        "package",
        "key_file",
        "book",
        "from_file",
        "signatures",
        "steps_json",
        "schema_file",
        "prompt_file",
        "witness_file",
        "request",
        "cache_dir",
        "vectors",
    }
)
_PATH_CONFINED_COMMANDS = frozenset({"ingest", "sql_query", "import", "export"})

# These commands own the process or can recursively start another server. The
# console can show their help and copyable command shape, but must not block the
# gateway thread or replace the process serving the UI. Their exact --help
# request only parses arguments and is safe to inspect. Store setup/install are
# safe because the runner pins their destination to the authenticated store.
_TERMINAL_ONLY = frozenset(
    {"daemon", "gateway", "serve", "watch", "evolve", "up", "setup", "providers", "demo", "conformance"}
)

_GROUPS: dict[str, tuple[str, ...]] = {
    "Capture": ("capture", "import", "trace", "ingest", "source"),
    "Curate": (
        "block",
        "community",
        "consolidate",
        "distill",
        "fact",
        "graph",
        "lesson",
        "observation",
        "ontology",
        "page",
        "saga",
        "taxonomy",
    ),
    "Measure": (
        "bench",
        "bill",
        "experiment",
        "gate",
        "impact",
        "overlap",
        "pilot",
        "proof",
        "prove",
        "reliability",
        "retrieval",
        "reward",
        "signals",
    ),
    "Explore": (
        "agent",
        "conversation",
        "defense",
        "doctor",
        "dream",
        "export",
        "fleet",
        "function",
        "index",
        "jobs",
        "kb",
        "memory",
        "procedural",
        "query",
        "recall",
        "redact",
        "session_ledger",
        "sql_query",
        "viz",
        "codegraph",
        "help",
    ),
    "Govern": (
        "policy",
        "assurance",
        "compression",
        "allocate",
        "lineage",
        "log",
        "incident",
        "promote",
        "safety",
        "frontier",
        "skill",
        "team",
        "stream",
        "erasure",
        "sentinel",
        "person",
    ),
    "Operate": (
        "account",
        "commons",
        "release",
        "sync",
        "migrate",
        "connect",
        "market",
        "tier",
        "pack",
        "license",
    ),
    "Setup": ("init", "install", "integration"),
    "Runtime": tuple(sorted(_TERMINAL_ONLY)),
}

_DESCRIPTIONS = {
    "tier": "Control UniMem namespace residency, hot/cold payloads and measured embedding generations.",
    "stream": "Subscribe to admitted UniMem memory changes and track downstream erasure acknowledgements.",
    "erasure": "Scan local stores for content residue before issuing a conditional verification receipt.",
    "team": "Measure UniMem writer contributions, nested holdouts and team incident tags.",
    "skill": "Induce, screen, measure and publish UniMem skills with signed causal evidence.",
    "help": "Find commands by topic, category and common-operation shortcuts.",
    "demo": "Run an offline tour of the memory loop: remember, measure, govern, learn.",
    "setup": "Guide runtime initialization, document ingestion or competitor-data migration.",
    "providers": "Discover LLM, embedding, vector and reranking providers and validate strict configurations.",
    "up": "Initialize a runtime with local, team or server settings and native agent hooks.",
    "migrate": "Import scoped competitor memories or migrate legacy configuration with a dry-run preview.",
    "connect": "Synchronize knowledge sources into an explicit memory scope.",
    "integration": "Configure adapters, connectors and marketplace clients.",
    "pack": "Install versioned vertical configuration bundles and run seeded offline buyer demos.",
    "codegraph": "Explore code dependencies and symbol relationships.",
    "memory": "Version, validate, commit and restore a git-backed memory store.",
    "evolve": "Use scoped memory recipes, standing questions, hard rules and coding-agent onboarding.",
    "query": "Search approved lessons using lexical and semantic retrieval for a task or question.",
    "recall": "Fuse semantic and lexical lessons, facts, temporal graph relations and conversations into context.",
    "index": "Build and refresh semantic embedding indexes for memory retrieval.",
    "fact": "Manage temporal, scoped atomic facts and their lifecycle.",
    "graph": "Inspect, render, and traverse the temporal knowledge graph.",
    "ingest": "Run ingestion of code, documents, logs, transcripts and multimodal sources.",
    "lesson": "Create, validate, edit, approve, reject, and inspect lessons.",
    "conversation": "Add, recall, summarize, profile, and forget conversation memory.",
    "experiment": "Design and analyze randomized memory holdout experiments.",
    "proof": "Track proof progress and the evidence needed for a causal verdict.",
    "reward": "Record graded outcomes, configure a utility, audit the rounding and read reward-scale effects.",
    "bench": "Run memory health and benchmark evaluations.",
    "defense": "Screen, redact, and block secrets, PII, and injection payloads.",
    "sql_query": "Run a guarded, read-only SQL query against a store-local SQLite database.",
    "page": "Manage versioned knowledge pages with dry-run diffs.",
    "saga": "Manage ordered incident and migration narratives.",
    "session_ledger": "Inspect per-session token, model, and cost attribution.",
    "procedural": "Record and replay structured agent procedures within token budgets.",
    "ontology": "Inspect or install the store knowledge-graph ontology.",
    "community": "Build and inspect deterministic topic communities.",
    "observation": "Consolidate evidence-grounded observations and trends.",
    "doctor": "Diagnose store integrity, retrieval, and configuration health.",
}

_EXAMPLES = {
    "stream": ["acks"],
    "erasure": ["verify", "--help"],
    "tier": ["status", "--help"],
    "team": ["writers"],
    "skill": ["--help"],
    "query": ["describe the task you are about to do", "--top-k", "5"],
    "recall": ["What should I know before this task?", "--budget", "1500"],
    "fact": ["search", "deployment rule"],
    "graph": ["query", "service:api", "--hops", "2"],
    "ingest": ["./docs", "--type", "docs", "--preview"],
    "lesson": ["list", "--status", "review"],
    "conversation": ["recall", "support", "What happened last time?"],
    "experiment": ["--status"],
    "proof": ["status"],
    "bench": ["--help"],
    "defense": ["screen", "paste content here", "--json"],
    "sql_query": ["./memory/conversations/default.db", "SELECT name FROM sqlite_master"],
    "page": ["list"],
    "saga": ["list"],
    "session_ledger": ["summary"],
    "procedural": ["list"],
    "ontology": ["show"],
    "community": ["list"],
    "observation": ["list"],
    "doctor": [],
}


@dataclass(frozen=True)
class CommandSpec:
    name: str
    group: str
    description: str
    runnable: bool
    reason: str = ""
    example: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"example": list(self.example)}


class UICommandError(ValueError):
    """A command request is invalid or not safe to run from the console."""

    def __init__(self, message: str, *, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.status = status
        self.code = code


class BoundedCapture(io.StringIO):
    """Retain a bounded prefix while reporting successful writes to CLI producers."""

    def __init__(self, limit: int = MAX_OUTPUT_CHARS):
        super().__init__()
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ValueError("capture limit must be a nonnegative integer")
        self.limit = limit
        self.seen = 0

    def write(self, text: str) -> int:
        room = max(0, self.limit - self.tell())
        super().write(text[:room])
        self.seen += len(text)
        return len(text)

    @property
    def truncated(self) -> bool:
        return self.seen > self.limit


# Default-deny unreviewed handlers while the operator has disabled approval.
# Match the parsed function, so argparse option ordering/abbreviations cannot
# disguise a write behind a read-only subcommand name. Help exits before a
# function is selected. Exact --help also remains available for lifecycle commands.
_READ_ONLY_HANDLERS = {
    "help": frozenset({"run"}),
    "doctor": frozenset({"run"}),
    "query": frozenset({"run"}),
    "recall": frozenset({"recall_run"}),
    "lesson": frozenset({"run_list", "run_validate", "run_history"}),
    "trace": frozenset({"run_list", "run_validate"}),
    "fact": frozenset({"run_list", "run_search", "run_explain"}),
    "conversation": frozenset({"run_spaces", "run_sessions", "run_profile", "run_recall"}),
    "release": frozenset({"run_list", "run_show", "run_diff", "run_env_current", "run_env_pending"}),
    "proof": frozenset({"run_status"}),
}
_LESSON_REVIEW_HANDLERS = frozenset({"run_approve", "run_reject", "run_revoke", "run_auto_approve", "run_edit"})
_MAX_CONCURRENT_COMMANDS = 4
_COMMAND_SLOTS = threading.BoundedSemaphore(_MAX_CONCURRENT_COMMANDS)


def _assert_store_paths(root: str, command: str, parsed: argparse.Namespace) -> None:
    from unimem import paths

    abs_root = os.path.abspath(root)

    def _check_candidate(raw: str) -> None:
        candidate = raw if os.path.isabs(raw) else os.path.join(abs_root, raw)
        try:
            paths.enforce_boundary(abs_root, candidate)
        except ValueError as exc:
            raise UICommandError(str(exc), status=403, code="forbidden") from exc

    for attr, value in vars(parsed).items():
        if attr in _PATH_ATTRS or (
            command in _PATH_CONFINED_COMMANDS and attr in {"target", "dir", "directory", "target_path"}
        ):
            if isinstance(value, str) and value.strip() and value.strip() != "-":
                _check_candidate(value.strip())
            elif isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, str) and item.strip() and item.strip() != "-":
                        _check_candidate(item.strip())


def _expected_command_module(command: str) -> str:
    from unimem import cli

    group = cli._COMMAND_GROUPS.get(command)
    if group:
        return f"unimem.commands.{group}"
    return f"unimem.commands.{command.replace('-', '_')}_cmd"


def _authorize(command: str, parsed: argparse.Namespace, *, allow_approval: bool, scope: str, root: str = "") -> None:
    fn = getattr(parsed, "func", None)
    handler = getattr(fn, "__name__", "")
    module = getattr(fn, "__module__", "")
    if command not in {"init", "install"} and (
        getattr(parsed, "dest", None) is not None or getattr(parsed, "root", None) is not None
    ):
        raise UICommandError("command arguments cannot override the gateway store root")
    if getattr(parsed, "force", False):
        raise UICommandError("force overrides are terminal-only", status=409, code="command_unavailable")
    if command == "lesson" and handler in _LESSON_REVIEW_HANDLERS:
        raise UICommandError(
            "lesson review and editor actions require the revision-checked endpoints or a terminal",
            status=409,
            code="command_unavailable",
        )
    if command == "prove" and getattr(parsed, "prove_cmd", "") in {"effect", "verify", "measurements"}:
        raise UICommandError(
            "private proof witnesses and native verifier enrollment require an operator terminal",
            status=409,
            code="command_unavailable",
        )
    if command == "person" and (
        getattr(parsed, "unimem_person", "") in {"present", "holder-key", "consent"} or getattr(parsed, "file", None)
    ):
        raise UICommandError(
            "holder keys, consent enrollment and local summary files require an operator terminal",
            status=409,
            code="command_unavailable",
        )
    if root:
        _assert_store_paths(root, command, parsed)
    # CLI scopes/spaces are caller-controlled routing parameters. They cannot
    # inherit the gateway's container namespace safely through an arbitrary CLI.
    if scope:
        raise UICommandError("scoped requests must use the scoped API endpoints", status=403, code="forbidden")
    if not allow_approval and (
        module != _expected_command_module(command) or handler not in _READ_ONLY_HANDLERS.get(command, ())
    ):
        raise UICommandError(
            "this command requires a gateway started with --allow-approval", status=403, code="approval_disabled"
        )


_COMMAND_LOCK = threading.RLock()


def _group_for(name: str) -> str:
    for group, names in _GROUPS.items():
        if name in names:
            return group
    return "Other"


def catalog() -> list[dict[str, Any]]:
    """Return every CLI command with a safe browser execution classification."""
    from unimem.cli import _COMMANDS

    return [
        CommandSpec(
            name=name,
            group=_group_for(name),
            description=_DESCRIPTIONS.get(name, f"Run the UniMem {name} command."),
            runnable=name not in _TERMINAL_ONLY,
            reason=(
                "Provider configuration is managed from an operator terminal."
                if name == "providers"
                else "Guided workflows require a terminal."
                if name == "setup"
                else "This command owns the gateway/process lifecycle and is available from a terminal."
                if name in _TERMINAL_ONLY
                else ""
            ),
            example=tuple(_EXAMPLES.get(name, ())),
        ).to_dict()
        for name in _COMMANDS
    ]


def _validate_args(args: object) -> list[str]:
    if args is None:
        return []
    if not isinstance(args, list) or len(args) > MAX_ARGS or not all(isinstance(a, str) for a in args):
        raise UICommandError(f"args must be a list of at most {MAX_ARGS} strings")
    # The browser cannot select a different store or a different process root.
    # All CLI code resolves the authenticated gateway's root through this env.
    for index, value in enumerate(args):
        option = value.split("=", 1)[0]
        if (
            option.startswith("--")
            and len(option) > 2
            and any(reserved.startswith(option) for reserved in ("--dest", "--root"))
        ):
            raise UICommandError(f"args[{index}] cannot override the gateway store root")
    return list(args)


def _subprocess_env(abs_root: str) -> dict[str, str]:
    env = dict(os.environ)
    env["UNIMEM_ROOT"] = abs_root
    env["PYTHONUTF8"] = "1"
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    existing = env.get("PYTHONPATH", "")
    if repo_root and (not existing or repo_root not in existing.split(os.pathsep)):
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing}" if existing else repo_root
    return env


def _coerce_text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def _read_bounded_stream(stream, limit_bytes: int, target: list[bytes], overflow: list[bool]) -> None:
    total = 0
    try:
        while True:
            chunk = stream.read(16_384)
            if not chunk:
                break
            if total < limit_bytes:
                keep = chunk[: limit_bytes - total]
                target.append(keep)
                total += len(keep)
            if len(chunk) > limit_bytes - (total - len(chunk)) or total >= limit_bytes:
                overflow[0] = True
    finally:
        stream.close()


def run(
    root: str, command: object, args: object = None, *, allow_approval: bool = False, scope: str = ""
) -> dict[str, Any]:
    """Run one allowlisted CLI command against *root* in an isolated subprocess and capture its output."""
    from unimem.cli import _COMMANDS, build_parser

    if not isinstance(command, str) or command not in _COMMANDS:
        raise UICommandError("unknown UniMem command")
    argv = _validate_args(args)
    if command in _TERMINAL_ONLY and argv != ["--help"]:
        raise UICommandError(f"{command} is terminal-only because it owns the gateway or process lifecycle")
    abs_root = os.path.abspath(root)
    command_args = [*argv, "--dest", abs_root] if command in {"init", "install"} else argv

    parser = build_parser(only=command)
    silent = io.StringIO()
    parsed = None
    parse_output = ""
    parse_code = 0
    try:
        # Parse before execution using buffered streams without altering process globals.
        import contextlib

        with contextlib.redirect_stdout(silent), contextlib.redirect_stderr(silent):
            parsed = parser.parse_args([command, *argv])
    except SystemExit as exc:
        parsed = None
        parse_output = silent.getvalue()
        parse_code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 2)
    if parsed is None:
        # Never bypass _authorize() by spawning a subprocess when argparse exited early.
        return {
            "command": command,
            "args": argv,
            "exit_code": parse_code,
            "ok": parse_code == 0,
            "stdout": parse_output[:MAX_OUTPUT_CHARS] if parse_code == 0 else "",
            "stderr": "" if parse_code == 0 else parse_output[:MAX_OUTPUT_CHARS],
            "truncated": len(parse_output) > MAX_OUTPUT_CHARS,
            "elapsed_ms": 0.0,
        }
    _authorize(command, parsed, allow_approval=allow_approval, scope=scope, root=abs_root)

    if not _COMMAND_SLOTS.acquire(blocking=False):
        raise UICommandError("too many concurrent console commands; try again shortly", status=429, code="rate_limited")
    started = time.perf_counter()
    env = _subprocess_env(abs_root)
    cmd = [sys.executable]
    if sys.version_info >= (3, 11):
        cmd.append("-P")
    cmd.extend(["-m", "unimem", command, *command_args])
    limit_bytes = MAX_OUTPUT_CHARS * 4 + 1
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_over = [False]
    err_over = [False]
    timed_out = False
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=abs_root if os.path.isdir(abs_root) else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if proc.stdout is None or proc.stderr is None:
            raise RuntimeError("failed to capture subprocess output pipes")
        t_out = threading.Thread(target=_read_bounded_stream, args=(proc.stdout, limit_bytes, out_chunks, out_over))
        t_err = threading.Thread(target=_read_bounded_stream, args=(proc.stderr, limit_bytes, err_chunks, err_over))
        t_out.daemon = True
        t_err.daemon = True
        t_out.start()
        t_err.start()
        try:
            exit_code = int(proc.wait(timeout=_SUBPROCESS_TIMEOUT_SECONDS))
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait(timeout=5.0)
            exit_code = 124
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
    finally:
        _COMMAND_SLOTS.release()
    raw_out = _coerce_text(b"".join(out_chunks))
    raw_err = _coerce_text(b"".join(err_chunks))
    if timed_out:
        raw_err += f"\n[unimem] command {command} timed out after {_SUBPROCESS_TIMEOUT_SECONDS:.0f}s\n"
    if not raw_out and not raw_err and parse_output:
        raw_out = parse_output
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "command": command,
        "args": argv,
        "exit_code": exit_code,
        "ok": exit_code == 0,
        "stdout": raw_out[:MAX_OUTPUT_CHARS],
        "stderr": raw_err[:MAX_OUTPUT_CHARS],
        "truncated": out_over[0] or err_over[0] or len(raw_out) > MAX_OUTPUT_CHARS or len(raw_err) > MAX_OUTPUT_CHARS,
        "elapsed_ms": elapsed_ms,
    }
