"""Private origin signers reject exposed keys and nonregular filesystem inputs."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from unimem import memory_authority, paths


def test_missing_bound_capability_cannot_change_forgetting_authority(tmp_path, monkeypatch):
    from unimem import capabilities, capability_io

    token = capabilities.CURRENT.set({"principal": "missing"})
    monkeypatch.setattr(capability_io, "current", lambda root: None)
    try:
        with pytest.raises(PermissionError, match="forgetting authority"):
            memory_authority.record_forgetting(str(tmp_path), "record", forgotten=True)
    finally:
        capabilities.CURRENT.reset(token)
    assert not (tmp_path / "memory" / "forgetting.jsonl").exists()


@pytest.mark.parametrize(
    "algorithm,filename",
    [
        ("hmac-sha256", ".origin-key"),
        ("ed25519", ".origin-ed25519-key"),
    ],
)
def test_origin_keys_remain_private_regular_files(tmp_path, algorithm, filename):
    key = memory_authority._key(str(tmp_path), create=True, algorithm=algorithm)
    assert key is not None and len(key) == 32
    assert memory_authority._key(str(tmp_path), algorithm=algorithm) == key
    path = tmp_path / "memory" / filename
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
        path.chmod(0o644)
        with pytest.raises(ValueError, match="private"):
            memory_authority._key(str(tmp_path), algorithm=algorithm)


def test_hardlinked_origin_signer_is_rejected(tmp_path):
    memory_authority._key(str(tmp_path), create=True)
    path = tmp_path / "memory" / ".origin-key"
    (tmp_path / "aliased-key").hardlink_to(path)
    with pytest.raises(ValueError, match="regular|link"):
        memory_authority._key(str(tmp_path))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX special files")
def test_fifo_origin_key_fails_without_waiting_for_a_writer(tmp_path):
    directory = tmp_path / "memory"
    directory.mkdir()
    os.mkfifo(directory / ".origin-key", 0o600)
    script = """
import sys
from unimem import memory_authority
try:
    memory_authority._key(sys.argv[1])
except ValueError:
    raise SystemExit(0)
raise SystemExit('FIFO was accepted as a private key')
"""
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stdout + result.stderr


def test_key_open_cannot_follow_a_symlink_swapped_after_validation(tmp_path, monkeypatch):
    memory_authority._key(str(tmp_path), create=True)
    path = tmp_path / "memory" / ".origin-key"
    outside = tmp_path / "outside-key"
    outside.write_bytes(b"x" * 32)
    original_islink = os.path.islink
    swapped = False

    def racing_islink(filename):
        nonlocal swapped
        result = original_islink(filename)
        if os.fspath(filename) == str(path) and not swapped:
            swapped = True
            path.unlink()
            path.symlink_to(outside)
        return result

    if not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("descriptor-level no-follow support required")
    monkeypatch.setattr(os.path, "islink", racing_islink)
    # Exercise the descriptor-validation path, not the in-memory key cache.
    memory_authority._KEY_CACHE.clear()
    with pytest.raises((OSError, ValueError)):
        memory_authority._key(str(tmp_path))
    assert swapped


@pytest.mark.requires_symlink
def test_cached_key_is_dropped_when_the_file_is_swapped_replaced_or_loosened(tmp_path):
    root = str(tmp_path)
    key = memory_authority._key(root, create=True)
    assert memory_authority._key(root) == key  # served from the cache
    path = tmp_path / "memory" / ".origin-key"

    outside = tmp_path / "outside-key"
    outside.write_bytes(b"y" * 32)
    os.chmod(outside, 0o600)
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        memory_authority._key(root)

    path.unlink()
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"z" * 32)
    os.chmod(replacement, 0o600)
    os.replace(replacement, path)
    assert memory_authority._key(root) == b"z" * 32  # new inode, re-read and re-validated

    if os.name != "nt":
        os.chmod(path, 0o644)
        with pytest.raises(ValueError, match="owner-only"):
            memory_authority._key(root)
        os.chmod(path, 0o600)
    path.unlink()
    assert memory_authority._key(root) is None


@pytest.mark.skipif(os.name != "nt", reason="requires Windows DACL semantics")
def test_legacy_windows_origin_key_with_only_privileged_inheritance_is_migrated(tmp_path):
    directory = tmp_path / "memory"
    directory.mkdir()
    path = directory / ".origin-key"
    secret = b"legacy" * 5 + b"xy"
    path.write_bytes(secret)
    from unimem import windows_acl

    assert len(windows_acl.file_dacl(path)) > 1  # normal inherited profile ACL
    assert memory_authority._key(str(tmp_path)) == secret
    sid = windows_acl.current_user_sid()
    entries = windows_acl.file_dacl(path)
    assert len(entries) == 1 and entries[0][2] == sid


@pytest.mark.skipif(os.name != "nt", reason="requires Windows DACL semantics")
def test_loosened_windows_origin_key_acl_invalidates_cache_and_is_rejected(tmp_path):
    root = str(tmp_path)
    key = memory_authority._key(root, create=True)
    assert memory_authority._key(root) == key  # cached signer bytes
    path = tmp_path / "memory" / ".origin-key"
    result = subprocess.run(
        ["icacls", str(path), "/grant", "*S-1-1-0:R"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    with pytest.raises(PermissionError, match="owner-only"):
        memory_authority._key(root)


def test_concurrent_first_signers_wait_for_key_initialization(tmp_path, monkeypatch):
    root = str(tmp_path)
    reserved = threading.Event()
    empty_read = threading.Event()
    finish = threading.Event()
    token_bytes = memory_authority.secrets.token_bytes
    fdopen = os.fdopen

    def reserve_then_write(size):
        reserved.set()
        assert finish.wait(5)
        return token_bytes(size)

    class ObserveRead:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            value = self.stream.read(size)
            if not value:
                empty_read.set()
            return value

    def observe(fd, mode, *args, **kwargs):
        stream = fdopen(fd, mode, *args, **kwargs)
        return ObserveRead(stream) if mode == "rb" else stream

    monkeypatch.setattr(memory_authority.secrets, "token_bytes", reserve_then_write)
    monkeypatch.setattr(os, "fdopen", observe)
    with ThreadPoolExecutor(2) as workers:
        creator = workers.submit(memory_authority._key, root, create=True)
        try:
            assert reserved.wait(5)
            follower = workers.submit(memory_authority._key, root, create=True)
            assert empty_read.wait(5)
        finally:
            finish.set()
        assert creator.result(timeout=5) == follower.result(timeout=5)


def test_listing_receipted_facts_does_not_rescan_the_origin_ledger_per_fact(tmp_path, monkeypatch):
    from unimem.client import MemoryClient
    from unimem.hierarchical import list_facts

    memory = MemoryClient(str(tmp_path), agent_id="a")
    for index in range(25):
        memory.add(f"Service {index} is owned by team {index % 5}.")
    scans = []
    original = memory_authority.previously_bound
    monkeypatch.setattr(
        memory_authority,
        "previously_bound",
        lambda root, record_id: scans.append(record_id) or original(root, record_id),
    )
    assert len(list_facts(str(tmp_path))) == 25
    assert scans == []


def test_journal_filename_validation_is_memoized_only_inside_a_checker_scope(tmp_path, monkeypatch):
    from unimem import frontier_protocol, paths

    root = str(tmp_path)
    os.makedirs(paths.memory_dir(root))
    calls = []
    original = paths.enforce_boundary
    monkeypatch.setattr(
        paths, "enforce_boundary", lambda *args, **kwargs: calls.append(args) or original(*args, **kwargs)
    )

    for _ in range(3):
        frontier_protocol.filename(root, "consent-state.json")
    assert len(calls) == 3  # no scope: every call validates

    calls.clear()
    token = frontier_protocol.FILENAME_MEMO.set({})
    try:
        for _ in range(3):
            frontier_protocol.filename(root, "consent-state.json")
        assert len(calls) == 1
        with pytest.raises(ValueError, match="invalid journal name"):
            frontier_protocol.filename(root, "../escape")
        with pytest.raises(ValueError, match="invalid journal name"):
            frontier_protocol.filename(root, "../escape")  # failures are never memoized
    finally:
        frontier_protocol.FILENAME_MEMO.reset(token)
    assert frontier_protocol.FILENAME_MEMO.get() is None


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_a_symlinked_journal_is_still_rejected_inside_a_checker_scope(tmp_path):
    from unimem import frontier_protocol, paths

    root = str(tmp_path)
    memory = paths.memory_dir(root)
    os.makedirs(memory)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    os.symlink(outside, os.path.join(memory, "consent-state.json"))
    token = frontier_protocol.FILENAME_MEMO.set({})
    try:
        with pytest.raises(Exception):
            frontier_protocol.filename(root, "consent-state.json")
        with pytest.raises(Exception):
            frontier_protocol.filename(root, "consent-state.json")
    finally:
        frontier_protocol.FILENAME_MEMO.reset(token)


def test_search_admits_facts_through_one_batch_checker_not_per_fact_permits(tmp_path, monkeypatch):
    from unimem import fact_store
    from unimem.client import MemoryClient
    from unimem.search_recipes import REGISTRY

    memory = MemoryClient(str(tmp_path), agent_id="a")
    for index in range(12):
        memory.add(f"Service {index} runbook says restart the pod then page oncall {index}.")
    fact_store.migrate(str(tmp_path))
    checkers = []
    original = memory_authority.fact_read_checker
    monkeypatch.setattr(
        memory_authority, "fact_read_checker", lambda *args, **kwargs: checkers.append(1) or original(*args, **kwargs)
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("search must not rebuild an admission checker per fact")

    monkeypatch.setattr(memory_authority, "permits", forbidden)
    rows = REGISTRY.retrieve("hybrid", str(tmp_path), "runbook oncall", context=["agent:a"], limit=10)
    assert rows
    assert len(checkers) < len(rows) * 2


def test_boundary_memo_skips_repeat_resolution_only_inside_a_scope_and_never_caches_failures(tmp_path, monkeypatch):
    base = tmp_path / "store"
    base.mkdir()
    (base / "inside.json").write_text("{}")
    resolutions = []
    original = paths._resolve_boundary
    monkeypatch.setattr(
        paths, "_resolve_boundary", lambda *args, **kwargs: resolutions.append(args) or original(*args, **kwargs)
    )

    for _ in range(3):
        paths.enforce_boundary(str(base), str(base / "inside.json"))
    assert len(resolutions) == 3  # no scope: every call resolves

    resolutions.clear()
    token = paths.BOUNDARY_MEMO.set({})
    try:
        for _ in range(3):
            paths.enforce_boundary(str(base), str(base / "inside.json"))
        assert len(resolutions) == 1
        resolutions.clear()
        for _ in range(2):
            with pytest.raises(paths.PathTraversalError):
                paths.enforce_boundary(str(base), str(tmp_path / "outside.json"))
        assert len(resolutions) == 2  # failures are re-evaluated every time
    finally:
        paths.BOUNDARY_MEMO.reset(token)
    assert paths.BOUNDARY_MEMO.get() is None


def test_admission_scope_reuses_decisions_but_keys_on_every_input(tmp_path, monkeypatch):
    import dataclasses

    from unimem.client import MemoryClient
    from unimem.hierarchical import list_facts

    memory = MemoryClient(str(tmp_path), agent_id="a")
    for index in range(6):
        memory.add(f"Service {index} is owned by team {index % 3}.")
    facts = list_facts(str(tmp_path))
    assert len(facts) == 6
    verifications = []
    original = memory_authority.verify
    monkeypatch.setattr(
        memory_authority, "verify", lambda *args, **kwargs: verifications.append(1) or original(*args, **kwargs)
    )

    first = memory_authority.fact_read_checker(str(tmp_path))
    second = memory_authority.fact_read_checker(str(tmp_path))
    with memory_authority.admission_scope():
        assert [first(fact) for fact in facts] == [True] * 6
        spent = len(verifications)
        assert [second(fact) for fact in facts] == [True] * 6
        assert len(verifications) == spent  # a second checker reuses this operation's decisions
        forged = dataclasses.replace(facts[0], statement="Service 0 is owned by nobody.")
        assert first(forged) is False  # changed content is a different key, never a stale yes
        assert memory_authority.fact_read_checker(str(tmp_path), action_class="deploy")(facts[1]) in (True, False)

    before = len(verifications)
    assert first(facts[0]) is True
    assert len(verifications) > before  # nothing is cached outside the scope
    assert memory_authority.ADMISSION_MEMO.get() is None


def _full_scan(ledger, wanted, accept):
    from unimem import _jsonl

    return {
        row["record"].get("id"): row
        for row in _jsonl.read_rows(ledger)
        if row.get("record", {}).get("id") in wanted and accept(row)
    }


def test_incremental_ledger_index_matches_a_full_scan_through_every_ledger_change(tmp_path):
    import json

    ledger = str(tmp_path / "origins.jsonl")
    accept = lambda row: row.get("ok", True)  # noqa: E731 - stands in for signature verification

    def write(lines, mode="w"):
        with open(ledger, mode, encoding="utf-8", newline="\n") as handle:
            handle.write("".join(lines))

    def row(identity, **extra):
        return json.dumps({"record": {"id": identity}, **extra}) + "\n"

    def check(*wanted_sets):
        for wanted in wanted_sets:
            assert memory_authority.ledger_rows(ledger, set(wanted), accept) == _full_scan(ledger, set(wanted), accept)

    assert memory_authority.ledger_rows(ledger, {"a"}, accept) == {}  # no ledger yet
    write(
        [
            row("a", n=1),
            row("b", n=1),
            "not json\n",
            "[1, 2]\n",
            row("a", n=2),
            "\n",
            json.dumps({"record": {"note": 1}}) + "\n",
        ]
    )
    check({"a"}, {"b"}, {"a", "b", "c"}, {None})
    write([row("a", n=3, ok=False)], "a")  # the newest row fails verification: the earlier valid one must win
    check({"a"}, {"a", "b"})
    write([row("c", n=1)], "a")
    check({"c"}, {"a", "b", "c"})
    with open(ledger, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"record": {"id": "d"}, "n": 1}))  # unterminated final row, still seen by a scan
    check({"d"}, {"a", "d"})
    with open(ledger, "a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n")  # now terminated
    check({"d"}, {"a", "d"})
    replacement = [row("a", n=9), row("z", n=1)]  # atomic replacement with a new inode
    os.replace(_write_temp(tmp_path, replacement), ledger)
    check({"a"}, {"b", "z"}, {"c", "d"})
    write([row("q", n=1)])  # in-place truncation to something shorter
    check({"q"}, {"a", "z"})
    write([row("a", n=1), row("r", n=1)])  # rewritten in place to a different, longer ledger
    check({"a"}, {"q", "r"})


def _write_temp(directory, lines):
    path = directory / "replacement.tmp"
    path.write_text("".join(lines), encoding="utf-8", newline="\n")
    return str(path)


def test_incremental_ledger_index_supports_top_level_ids_and_first_row_wins(tmp_path):
    import json

    journal = str(tmp_path / "recall-receipts.jsonl")

    def full_scan_first(occasion):
        from unimem import _jsonl

        return next((row for row in _jsonl.read_rows(journal) if row.get("id") == occasion), None)

    def lookup(occasion):
        return memory_authority.ledger_rows(journal, {occasion}, lambda row: True, key_path=("id",), first=True).get(
            occasion
        )

    assert lookup("o1") is None
    with open(journal, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"id": "o1", "n": 1}) + "\n" + json.dumps({"id": "o2", "n": 1}) + "\n")
    assert lookup("o1") == full_scan_first("o1") == {"id": "o1", "n": 1}
    with open(journal, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"id": "o1", "n": 2}) + "\n" + json.dumps({"id": "o3", "n": 1}) + "\n")
    assert lookup("o1") == full_scan_first("o1") == {"id": "o1", "n": 1}  # the earliest row is kept
    assert lookup("o3") == full_scan_first("o3")
    assert lookup("missing") is None and full_scan_first("missing") is None
