"""Write-time origin binding and action-specific filtering for governed facts.

The store operator owns the local key. Text and scope labels cannot nominate
their authority; a gateway supplies the authenticated writer context instead.
Derived facts inherit the minimum trust of their authenticated source records.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import threading
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from unimem import _jsonl, capabilities, origin, paths

TRUST = {"external": 0, "tool": 1, "agent": 1, "user": 2, "operator": 3}
WRITER: ContextVar[tuple[str, str]] = ContextVar("unimem_memory_writer", default=("local", "operator"))


def is_operator() -> bool:
    """Administrative authority belongs to the undelegated store operator.

    A capability narrows primary authentication even when the enclosing service
    writer is an operator or its leaf has the highest integrity ceiling.
    """
    return capabilities.CURRENT.get() is None and WRITER.get()[1] == "operator"


def bound_writer() -> tuple[str, str]:
    principal, authority = WRITER.get()
    value = capabilities.CURRENT.get()
    if value is None:
        return principal, authority
    from unimem import capability_io

    capability_io.current(value["root"])
    rank = min(TRUST[authority], TRUST[value["authority"]], value["verified"]["caveats"]["ceiling"])
    bounded = next(name for name in ("external", "agent", "user", "operator") if TRUST[name] == rank)
    return value["principal"], bounded


@contextmanager
def writer(principal: str, authority: str):
    if authority not in TRUST or not isinstance(principal, str) or not principal:
        raise ValueError("invalid authenticated writer")
    if capabilities.CURRENT.get() is not None:
        actual_principal, actual_authority = bound_writer()
        principal = actual_principal
        authority = min((authority, actual_authority), key=lambda name: TRUST[name])
    token = WRITER.set((principal, authority))
    try:
        yield
    finally:
        WRITER.reset(token)


def _key(root: str, *, create: bool = False, algorithm: str = "hmac-sha256", durable: bool = True) -> bytes | None:
    filename = os.path.join(paths.memory_dir(root), ".origin-ed25519-key" if algorithm == "ed25519" else ".origin-key")
    paths.enforce_boundary(root, filename)
    if create and not os.path.lexists(filename):
        paths.safe_prepare_output_path(filename)
        with _jsonl.locked(filename):
            try:
                fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as fh:
                    if os.name == "nt":
                        from unimem import windows_acl

                        # Restrict the empty file before secret bytes enter it;
                        # Windows creation modes do not express DACLs.
                        windows_acl.make_owner_only(filename)
                    fh.write(secrets.token_bytes(32))
                    fh.flush()
                    if durable:
                        os.fsync(fh.fileno())
    # Recall verifies hundreds of origins per request; re-reading the key file each time
    # dominated latency. Reuse a key only while the file's identity and permission metadata
    # are unchanged: any replacement, rewrite, chmod, chown, hardlink or symlink swap changes
    # the stamp and falls through to the full descriptor validation below.
    try:
        listed = os.lstat(filename)
    except FileNotFoundError:
        _KEY_CACHE.pop(filename, None)
        return None
    if stat.S_ISLNK(listed.st_mode):
        raise ValueError("origin key must not be a symlink")
    cached = _KEY_CACHE.get(filename)
    if cached is not None and cached[0] == _key_stamp(filename, listed):
        return cached[1]
    if os.name == "nt":
        from unimem import windows_acl

        # POSIX mode bits do not describe a Windows DACL. A long-lived signer
        # must fail closed after exposure rather than silently repair and keep
        # trusting potentially copied key bytes. ACL edits also change
        # FILE_BASIC_INFO ChangeTime, so a matching cache entry could not have
        # been loosened since it was validated.
        windows_acl.ensure_private_credential(filename)
    try:
        if os.path.islink(filename):
            raise ValueError("origin key must not be a symlink")
        # Validate the opened descriptor rather than a path checked before open.
        # Nonblocking mode makes special files fail without waiting for a writer.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(filename, flags)
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("origin key must be a regular file without hardlinks")
            if os.name != "nt" and ((hasattr(os, "getuid") and info.st_uid != os.getuid()) or info.st_mode & 0o077):
                raise ValueError("origin key requires private owner-only access")
            key = fh.read(33)
    except FileNotFoundError:
        _KEY_CACHE.pop(filename, None)
        return None
    if len(key) != 32:
        if create:
            # Another first signer may have reserved the exclusive file but
            # not flushed its bytes yet. Wait for its creation lock and retry
            # once without creating or repairing an invalid existing key.
            with _jsonl.locked(filename):
                return _key(root, algorithm=algorithm)
        raise ValueError("invalid origin key")
    if len(_KEY_CACHE) >= _KEY_CACHE_MAX:
        _KEY_CACHE.clear()
    _KEY_CACHE[filename] = (_key_stamp(filename, info), key)
    return key


_KEY_CACHE: dict[str, tuple[tuple[int, ...], bytes]] = {}
_KEY_CACHE_MAX = 256


def _key_stamp(filename: str, info: os.stat_result) -> tuple[int, ...]:
    identity = paths.file_cache_identity(filename, info)
    return (*identity, info.st_mode, info.st_uid, info.st_nlink)


def trace_record(trace: dict, *, context: str | None = None, solution: str | None = None) -> dict:
    """Bind content and metadata that determine evidence eligibility and outcomes."""
    record = {
        "id": trace.get("id"),
        "context": trace.get("context_text", "") if context is None else context,
        "solution": trace.get("solution_text", "") if solution is None else solution,
        "scopes": trace.get("scopes", []),
        "outcome": trace.get("outcome", {}),
        "expires": trace.get("expires"),
        "expires_at": trace.get("expires_at"),
        "valid_from": trace.get("valid_from"),
        "valid_until": trace.get("valid_until"),
        "procedure": trace.get("extensions", {}).get("profile", {}).get("procedure", {}),
    }
    if trace.get("source_traces"):
        record["source_traces"] = trace["source_traces"]
    return record


def fact_record(fact) -> dict:
    return {
        name: getattr(fact, name)
        for name in (
            "id",
            "statement",
            "category",
            "scopes",
            "valid_from",
            "valid_until",
            "expires_at",
            "source_traces",
            "memory_type",
        )
    }


_SIGNING_CONFIG_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}
_SIGNING_CONFIG_DEFAULT: dict = {"algorithm": "hmac-sha256"}


def _file_stamp(filename: str) -> tuple[int, int, int] | None:
    try:
        info = os.stat(filename)
    except FileNotFoundError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


def signing_config(root: str) -> dict:
    filename = os.path.join(paths.memory_dir(root), "origin-signing.json")
    # Boundary is enforced on every call, cache hit or not; a symlinked memory
    # directory must not be able to escape the store root.
    paths.enforce_boundary(root, filename)
    stamp = _file_stamp(filename)
    if stamp is None:
        _SIGNING_CONFIG_CACHE.pop(filename, None)
        return dict(_SIGNING_CONFIG_DEFAULT)
    cached = _SIGNING_CONFIG_CACHE.get(filename)
    if cached is not None and cached[0] == stamp:
        return dict(cached[1])
    try:
        with open(filename, encoding="utf-8") as fh:
            config = json.load(fh)
        if not isinstance(config, dict) or config.get("algorithm") not in ("ed25519", "hmac-sha256"):
            raise ValueError("invalid store signing configuration")
        if "public_key" in config:
            pk = config["public_key"]
            if not isinstance(pk, str) or len(bytes.fromhex(pk)) != 32:
                raise ValueError("invalid pinned Ed25519 public key")
    except FileNotFoundError:
        _SIGNING_CONFIG_CACHE.pop(filename, None)
        return dict(_SIGNING_CONFIG_DEFAULT)
    _SIGNING_CONFIG_CACHE[filename] = (stamp, config)
    return dict(config)


def _collect_legacy_receipt_digests(root: str) -> list[str]:
    """Snapshot verified pre-upgrade HMAC receipts before retiring `.origin-key`."""
    import hashlib

    key = _key(root, algorithm="hmac-sha256")
    if key is None:
        return []
    digests: set[str] = set()
    memory_dir = paths.memory_dir(root)
    if not os.path.isdir(memory_dir):
        return []
    for entry in sorted(os.listdir(memory_dir)):
        if not entry.endswith(".jsonl"):
            continue
        path = os.path.join(memory_dir, entry)
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        for row in _jsonl.read_rows(path):
            if not isinstance(row, dict):
                continue
            candidates = []
            if "signature" in row and "record" in row:
                candidates.append(row)
            nested = row.get("origin")
            if isinstance(nested, dict) and "signature" in nested and "record" in nested:
                candidates.append(nested)
            for receipt in candidates:
                if receipt.get("algorithm", "hmac-sha256") != "hmac-sha256":
                    continue
                if receipt.get("authority") not in TRUST:
                    continue
                principal = origin.Principal(receipt.get("principal", ""), "local-store", receipt["authority"], key)
                if origin.verify(receipt, {principal.id: principal}):
                    digests.add(hashlib.sha256(origin._bytes(receipt)).hexdigest())
    return sorted(digests)


def _retire_legacy_hmac_key(root: str) -> None:
    """Securely wipe and retire legacy symmetric `.origin-key` after Ed25519 activation."""
    legacy_path = os.path.join(paths.memory_dir(root), ".origin-key")
    _KEY_CACHE.pop(legacy_path, None)
    if not os.path.lexists(legacy_path):
        return
    try:
        if os.path.isfile(legacy_path) and not os.path.islink(legacy_path):
            size = os.path.getsize(legacy_path)
            if size > 0:
                with open(legacy_path, "r+b") as fh:
                    fh.write(b"\x00" * size)
                    fh.flush()
                    os.fsync(fh.fileno())
        os.unlink(legacy_path)
    except OSError:
        retired = legacy_path + ".retired"
        with _jsonl.locked(legacy_path):
            if os.path.lexists(legacy_path):
                os.replace(legacy_path, retired)


def configure_signing(root: str, *, algorithm: str = "ed25519") -> dict:
    if not is_operator():
        raise PermissionError("only an operator can configure store signing")
    if algorithm not in ("ed25519", "hmac-sha256"):
        raise ValueError("unsupported signing algorithm")
    prior = signing_config(root)
    config = {**prior, "algorithm": algorithm}
    if algorithm == "ed25519":
        key = _key(root, create="public_key" not in config, algorithm=algorithm)
        if key is None:
            raise PermissionError("configured Ed25519 private key is missing")
        config["public_key"] = origin.ed25519_public_bytes(key).hex()
        pinned = set(prior.get("legacy_receipts", ())) | set(_collect_legacy_receipt_digests(root))
        if pinned:
            config["legacy_receipts"] = sorted(pinned)
        _retire_legacy_hmac_key(root)
    _jsonl.write_json(os.path.join(paths.memory_dir(root), "origin-signing.json"), config)
    return config


def verify(root: str, receipt: dict, record: dict | None = None) -> bool:
    import hashlib

    if receipt.get("authority") not in TRUST:
        return False
    configured = signing_config(root)
    expected_alg = configured.get("algorithm", "hmac-sha256")
    algorithm = receipt.get("algorithm", "hmac-sha256")
    verified_crypto = False
    if expected_alg == "ed25519":
        if algorithm != "ed25519":
            pinned = configured.get("legacy_receipts") or ()
            if not pinned:
                return False
            receipt_hash = hashlib.sha256(origin._bytes(receipt)).hexdigest()
            if receipt_hash not in set(pinned):
                return False
            verified_crypto = True
        else:
            try:
                public = bytes.fromhex(configured["public_key"])
            except (ValueError, KeyError):
                return False
            principal = origin.Principal(
                receipt.get("principal", ""), "local-store", receipt["authority"], b"", "ed25519", public
            )
            verified_crypto = origin.verify(receipt, {principal.id: principal})
    else:
        if algorithm != "hmac-sha256":
            return False
        key = _key(root)
        if key is None:
            return False
        principal = origin.Principal(receipt.get("principal", ""), "local-store", receipt["authority"], key)
        verified_crypto = origin.verify(receipt, {principal.id: principal})
    if not verified_crypto:
        return False
    expected = receipt.get("record")
    matches = record is None or expected == record
    # Earlier v2 trace receipts did not bind an empty source list. Admit only
    # that exact legacy omission; adding a parent still invalidates its signature.
    if (
        not matches
        and record is not None
        and isinstance(expected, dict)
        and record_class(expected) == "trace"
        and not expected.get("source_traces")
        and not record.get("source_traces")
    ):
        matches = {k: v for k, v in expected.items() if k != "source_traces"} == {
            k: v for k, v in record.items() if k != "source_traces"
        }
    return matches


class _LedgerIndex:
    """Where each record id's rows sit in an append-only origin ledger, extended from the unread tail.

    ``bind`` needs only the prior rows of the record and its sources, but scanned the whole ledger on every
    write, and ``reflect`` appends several rows per call, so every later write got slower. The index is
    rebuilt if the file is replaced, shrinks, or its last indexed bytes change; otherwise only appended rows
    are parsed. Reads happen under the ledger's lock, so the file is stable while it is used.
    """

    __slots__ = ("device", "inode", "offset", "guard", "rows")  # rows: id -> [(start, end), ...] in file order

    def __init__(self) -> None:
        self.device = self.inode = self.offset = 0
        self.guard = b""
        self.rows: dict[Any, list[tuple[int, int]]] = {}


_LEDGER_INDEXES: OrderedDict[tuple[str, tuple[str, ...]], _LedgerIndex] = OrderedDict()
_LEDGER_INDEX_LOCK = threading.Lock()
_LEDGER_INDEX_MAX = 8
_GUARD_BYTES = 64


def _row_key(row: dict | None, key_path: tuple[str, ...]) -> tuple[bool, Any]:
    """The identity a row is filed under: ``row[a].get(b)...``, defaulting missing parents to empty objects."""
    value: Any = row
    for name in key_path[:-1]:
        if not isinstance(value, dict):
            return False, None
        value = value.get(name, {})
    if not isinstance(value, dict):
        return False, None
    identity = value.get(key_path[-1])
    return _hashable(identity), identity


def ledger_rows(
    ledger: str,
    wanted: set,
    accept: Callable[[dict], bool],
    *,
    key_path: tuple[str, ...] = ("record", "id"),
    first: bool = False,
) -> dict[Any, dict]:
    """One approved row per wanted identity, equal to scanning the whole append-only ledger.

    The last approved row wins by default (``first=True`` keeps the earliest). Rows are located through an
    index that is extended only from newly appended bytes, so the cost does not grow with ledger history.
    """
    try:
        handle = open(ledger, "rb")
    except FileNotFoundError:
        return {}
    with handle, _LEDGER_INDEX_LOCK:
        info = os.fstat(handle.fileno())
        key = (os.path.abspath(ledger), key_path)
        index = _LEDGER_INDEXES.get(key)
        if index is not None:
            intact = (index.device, index.inode) == (info.st_dev, info.st_ino) and info.st_size >= index.offset
            if intact and index.offset:
                handle.seek(max(0, index.offset - len(index.guard)))
                intact = handle.read(len(index.guard)) == index.guard
            if not intact:
                index = None
        if index is None:
            index = _LedgerIndex()
            index.device, index.inode = info.st_dev, info.st_ino
        handle.seek(index.offset)
        fresh = handle.read()
        committed = fresh[: fresh.rfind(b"\n") + 1]
        added: dict[Any, list[tuple[int, int]]] = {}
        position = index.offset
        for line in committed.splitlines(keepends=True):
            start, position = position, position + len(line)
            keyed, identity = _row_key(_parse_ledger_line(line), key_path)
            if keyed:
                added.setdefault(identity, []).append((start, position))
        for identity, spans in added.items():
            index.rows.setdefault(identity, []).extend(spans)
        index.offset += len(committed)
        index.guard = committed[-_GUARD_BYTES:] if committed else index.guard
        _LEDGER_INDEXES[key] = index
        _LEDGER_INDEXES.move_to_end(key)
        while len(_LEDGER_INDEXES) > _LEDGER_INDEX_MAX:
            _LEDGER_INDEXES.popitem(last=False)
        spans_by_id = {identity: list(index.rows.get(identity, ())) for identity in wanted}
        trailing = fresh[len(committed) :]
        found: dict[Any, dict] = {}
        for identity, spans in spans_by_id.items():
            for start, end in spans if first else reversed(spans):
                handle.seek(start)
                row = _parse_ledger_line(handle.read(end - start))
                if row is not None and accept(row):
                    found[identity] = row
                    break
        if trailing.strip():
            # An unterminated final row is not committed to the index, but a full scan would still see it.
            row = _parse_ledger_line(trailing)
            keyed, identity = _row_key(row, key_path)
            if keyed and identity in wanted and row is not None and accept(row):
                if not (first and identity in found):
                    found[identity] = row
        return found


def _hashable(value: Any) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True


def _parse_ledger_line(line: bytes) -> dict | None:
    text = line.decode("utf-8").strip()
    if not text:
        return None
    try:
        row = json.loads(text)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def bind(root: str, record: dict, *, sources: list[str] | None = None, _redact_history: bool = False) -> dict:
    from unimem import safety

    if _redact_history and not is_operator():
        raise PermissionError("only the store operator can replace redacted origin history")
    if record_class(record) != "journal":
        from unimem import policy_io

        policy_io.assert_write(root, record)
    if record.get("id"):
        safety.assert_mutable(root, [record["id"]])
    principal_id, authority = bound_writer()
    if capabilities.CURRENT.get() is not None and record_class(record) != "journal":
        from unimem import capability_io

        effective = capability_io.before_write(root, record)
        if effective:
            principal_id, authority = effective
    algorithm = signing_config(root)["algorithm"]
    config = signing_config(root)
    key = _key(root, create=algorithm != "ed25519" or "public_key" not in config, algorithm=algorithm)
    if key is None:
        raise PermissionError("this public-verifier store has no signing key")
    if algorithm == "ed25519":
        public = origin.ed25519_public_bytes(key).hex()
        if config.get("public_key") != public:
            raise PermissionError("private signing key differs from the pinned public key")
    ledger = os.path.join(paths.memory_dir(root), "origins.jsonl")
    with _jsonl.locked(ledger):
        wanted = set(sources or []) | {record.get("id")}
        prior = ledger_rows(ledger, wanted, lambda row: verify(root, row))
        before = prior.get(record.get("id"))
        if before and record_class(before["record"]) != record_class(record):
            raise ValueError("origin record id is already bound to a different record kind")
        if before:
            authority = min((authority, before["authority"]), key=lambda name: TRUST[name])
        inherited = [prior.get(source) for source in sources or []]
        if record_class(record) != "journal":
            _check_source_scopes(record.get("scopes", []), [r["record"].get("scopes", []) for r in inherited if r])
        if inherited:
            ranks = [TRUST[r["authority"]] if r else 0 for r in inherited]
            minimum = min(TRUST[authority], *ranks)
            authority = next(name for name in ("external", "agent", "user", "operator") if TRUST[name] == minimum)
        signed = origin.bind(record, origin.Principal(principal_id, "local-store", authority, key, algorithm))
        if _redact_history:
            retained = [row for row in _jsonl.read_rows(ledger) if row.get("record", {}).get("id") != record.get("id")]
            _jsonl.write_rows(ledger, [*retained, signed])
        else:
            _jsonl.append_row(ledger, signed)
    if record.get("id"):
        from unimem import lineage

        lineage.attest(root, record, signed, inputs=sources or source_ids(record), operation=record_class(record))
        from unimem import transparency_log

        transparency_log.append(root, "write", {"id": record["id"], "content_hash": signed["digest"]}, receipt=False)
    return signed


def _check_source_scopes(derived: list[str], sources: list[list[str]]) -> None:
    """A derivation may narrow visibility, never broaden an authenticated owner scope."""

    def dimensions(labels):
        if not isinstance(labels, list) or len(labels) > 128:
            raise ValueError("scope labels must be a bounded list")
        groups = {}
        for label in labels:
            if not isinstance(label, str) or not 1 <= len(label) <= 256:
                raise ValueError("invalid scope label")
            dimension, _, value = label.partition(":")
            groups.setdefault(dimension, set()).add(value)
        return groups

    wanted = dimensions(derived)
    for source in sources:
        for dimension, owners in dimensions(source).items():
            if wanted.get(dimension) != owners:
                raise PermissionError("derived memory must preserve every authenticated source owner scope")


def permits(root: str, fact, *, action_class: str = "") -> bool:
    return fact_read_checker(root, action_class=action_class)(fact)


def _authority_policy(root: str) -> dict | None:
    import yaml

    filename = os.path.join(paths.memory_dir(root), "authority-policy.yaml")
    try:
        with open(filename, encoding="utf-8") as fh:
            policy = yaml.safe_load(fh)
    except FileNotFoundError:
        return None
    if not isinstance(policy, dict) or not isinstance(policy.get("actions"), dict):
        raise ValueError("authority policy requires an actions mapping")
    return policy


def _permits_record_with(
    root: str,
    receipt: dict,
    record: dict,
    *,
    action_class: str = "",
    lineage_blocked: Callable[[str], bool],
    bound_ids: set[str] | None = None,
    policy: dict | None | object = ...,
    include_forgotten: bool = False,
) -> bool:
    from unimem import interference

    if capabilities.CURRENT.get() is not None:
        from unimem import capability_io

        if not capability_io.permits(root, record):
            return False
    record_id = record.get("id", "")
    if not interference.read_allowed(root, record_id):
        return False
    if not include_forgotten and lineage_blocked(record_id):
        return False
    if not receipt and (record_id in bound_ids if bound_ids is not None else previously_bound(root, record_id)):
        return False  # Removing a receipt is not a migration back to unsigned legacy data.
    if receipt and not verify(root, receipt, record):
        return False
    from unimem import policy_io, sycophancy_io

    if not policy_io.permits(root, record):
        return False
    from unimem import policy_relations

    namespace = {"fact": "facts", "trace": "traces"}.get(record_class(record))
    if namespace and record_id not in policy_relations.authorized_ids(root, [record_id], namespace):
        return False
    if not sycophancy_io.read_allowed(root, record, action_class):
        return False
    if not action_class:
        return True
    loaded_policy = _authority_policy(root) if policy is ... else policy
    if loaded_policy is None:
        return True
    assert isinstance(loaded_policy, dict)
    minimum = loaded_policy["actions"].get(action_class, loaded_policy.get("default", "operator"))
    if minimum not in TRUST:
        raise ValueError("unknown minimum origin authority")
    return TRUST.get(receipt.get("authority", "external"), 0) >= TRUST[minimum]


ADMISSION_MEMO: ContextVar[dict[tuple, bool] | None] = ContextVar("unimem_admission_memo", default=None)


@contextmanager
def admission_scope():
    """Reuse fact read-admission decisions within one operation (a recall or reflection pass).

    Several retrieval stages re-admit the same facts through separate checkers. Inside this scope an
    identical fact is verified once; every input to the decision is part of the key, errors are never
    cached, and nothing is shared outside the scope. Like the ledger snapshots, it is one operation's view.
    """
    if ADMISSION_MEMO.get() is not None:
        yield
        return
    token = ADMISSION_MEMO.set({})
    try:
        yield
    finally:
        ADMISSION_MEMO.reset(token)


def _admission_key(root: str, action_class: str, include_forgotten: bool, fact) -> tuple | None:
    try:
        return (
            root,
            action_class,
            include_forgotten,
            id(capabilities.CURRENT.get()),
            bool(getattr(fact, "forgotten", False)),
            json.dumps(fact_record(fact), sort_keys=True, default=str),
            json.dumps(fact.origin, sort_keys=True, default=str),
        )
    except (AttributeError, TypeError, ValueError):
        return None


def fact_read_checker(root: str, *, include_forgotten: bool = False, action_class: str = "") -> Callable[[Any], bool]:
    """Return a batch-amortized read-admission predicate for AtomicFact records."""
    origins_path = os.path.join(paths.memory_dir(root), "origins.jsonl")
    origins_cache: list[list[dict] | None] = [None]

    def read_origins() -> list[dict]:
        rows = origins_cache[0]
        if rows is None:
            rows = [row for row in _jsonl.read_rows(origins_path) if isinstance(row, dict)]
            origins_cache[0] = rows
        return rows

    blocked_check = lineage_checker(root, _origins_reader=read_origins)
    bound_ids_cache: list[set[str] | None] = [None]
    policy_cache: list[Any] = [...]

    journal_names: dict[tuple[str, str], str] = {}
    boundaries: dict[tuple[str, str, bool], str] = {}

    def admitted(fact) -> bool:
        # Journal path validation is stable within one batch, like the ledger snapshots above.
        from unimem import frontier_protocol

        memo = ADMISSION_MEMO.get()
        key = _admission_key(root, action_class, include_forgotten, fact) if memo is not None else None
        if memo is not None and key is not None and key in memo:
            return memo[key]
        token = (
            None
            if frontier_protocol.FILENAME_MEMO.get() is not None
            else frontier_protocol.FILENAME_MEMO.set(journal_names)
        )
        boundary_token = None if paths.BOUNDARY_MEMO.get() is not None else paths.BOUNDARY_MEMO.set(boundaries)
        try:
            result = _admitted(fact)
        finally:
            if boundary_token is not None:
                paths.BOUNDARY_MEMO.reset(boundary_token)
            if token is not None:
                frontier_protocol.FILENAME_MEMO.reset(token)
        if memo is not None and key is not None:
            memo[key] = result
        return result

    def _admitted(fact) -> bool:
        if getattr(fact, "forgotten", False) and not include_forgotten:
            return False
        if not getattr(fact, "origin", None) and bound_ids_cache[0] is None:
            bound_ids_cache[0] = {
                rid for row in read_origins() if isinstance((rid := row.get("record", {}).get("id")), str)
            }
        if action_class and policy_cache[0] is ...:
            policy_cache[0] = _authority_policy(root)
        return _permits_record_with(
            root,
            fact.origin,
            fact_record(fact),
            action_class=action_class,
            lineage_blocked=blocked_check,
            bound_ids=bound_ids_cache[0],
            policy=policy_cache[0],
            include_forgotten=include_forgotten,
        )

    return admitted


def permits_record(root: str, receipt: dict, record: dict, *, action_class: str = "") -> bool:
    return _permits_record_with(
        root,
        receipt,
        record,
        action_class=action_class,
        lineage_blocked=lambda rid: lineage_blocked(root, rid),
    )


def previously_bound(root: str, record_id: str) -> bool:
    return any(
        row.get("record", {}).get("id") == record_id
        for row in _jsonl.read_rows(os.path.join(paths.memory_dir(root), "origins.jsonl"))
    )


def source_ids(record: dict) -> list[str]:
    return sorted(set([*record.get("source_traces", []), *record.get("data", {}).get("sources", [])]))


def lineage_blocked(root: str, record_id: str, *, canonical_only: bool = False) -> bool:
    return lineage_checker(root, canonical_only=canonical_only)(record_id)


def lineage_checker(
    root: str,
    *,
    canonical_only: bool = False,
    _origins_reader: Callable[[], list[dict]] | None = None,
) -> Callable[[str], bool]:
    """A reusable ``lineage_blocked`` for one batch of identities.

    ``lineage_blocked`` re-reads and signature-verifies forgetting.jsonl (and,
    once anything is forgotten, all of origins.jsonl) on every call, so a loop
    over N facts cost O(N * (F + O)) verifications -- quadratic, since origins
    grow with facts (1k facts with 1k origins: ~4 min). The checker loads and
    verifies each ledger at most once, on first need, so per-identity order of
    checks (sentinel, quarantine, then ledgers) and error behavior match.
    Use it within one operation; it snapshots the ledgers it has read.
    """
    memory = paths.memory_dir(root)
    forgetting_file = os.path.join(memory, "forgetting.jsonl")
    quarantine = not canonical_only and os.path.isfile(os.path.join(memory, "capabilities.json"))
    ledger: dict[str, Any] = {}

    def forgotten() -> dict[str, Any] | None:
        if "forgotten" not in ledger:
            if not os.path.isfile(forgetting_file):
                ledger["forgotten"] = None
            else:
                rows = {}
                for row in _jsonl.read_rows(forgetting_file):
                    record = {k: v for k, v in row.items() if k != "origin"}
                    if not verify(root, row.get("origin", {}), record):
                        raise PermissionError("forgetting receipt is invalid")
                    rows[row["target_id"]] = row["forgotten"]
                ledger["forgotten"] = rows if any(rows.values()) else None
        return ledger["forgotten"]

    def parents() -> dict[str, list[str]]:
        if "parents" not in ledger:
            merged: dict[str, set[str]] = {}
            rows = (
                _origins_reader()
                if _origins_reader is not None
                else _jsonl.read_rows(os.path.join(memory, "origins.jsonl"))
            )
            for row in rows:
                if not verify(root, row):
                    continue
                rid = row.get("record", {}).get("id")
                if not isinstance(rid, str) or not rid:
                    continue
                existing = merged.setdefault(rid, set())
                existing.update(source_ids(row["record"]))
            ledger["parents"] = {rid: sorted(deps) for rid, deps in merged.items()}
        return ledger["parents"]

    def blocked(record_id: str) -> bool:
        if not canonical_only:
            from unimem import sentinel_io

            if sentinel_io.blocked(root, record_id):
                return True
        if quarantine:
            from unimem import capability_io

            if capability_io.quarantined(root, record_id):
                return True
        targets = forgotten()
        if targets is None:
            return False
        graph = parents()
        pending, visited = [record_id], set()
        while pending:
            item = pending.pop()
            if targets.get(item):
                return True
            if item in visited:
                continue
            visited.add(item)
            pending.extend(graph.get(item, []))
        return False

    return blocked


def record_forgetting(root: str, record_id: str, *, forgotten: bool):
    """Append a forgetting revocation (or, operator only, its reversal) for `record_id`.

    Forgetting needs at least agent authority or a delegated forget capability;
    restoring a revoked record would undo erasures and incident revocations, so
    only the undelegated store operator may do it.
    """
    if not isinstance(record_id, str) or not record_id or len(record_id) > 1024:
        raise ValueError("forgetting target must be a nonempty record identifier")
    if not forgotten and not is_operator():
        raise PermissionError("only the store operator can restore a forgotten record")
    if capabilities.CURRENT.get() is None and TRUST[WRITER.get()[1]] < TRUST["agent"]:
        raise PermissionError("untrusted writers cannot change canonical forgetting authority")
    if capabilities.CURRENT.get() is not None:
        from unimem import capability_io

        delegated = capability_io.current(root)
        if delegated is None or delegated["operation"] != ("forget" if forgotten else "write"):
            raise PermissionError("UniMem capability cannot change canonical forgetting authority")
    if forgotten:
        from unimem import incident, safety

        incident.assert_unpinned(root, [record_id])
        safety.assert_mutable(root, [record_id])
    path = os.path.join(paths.memory_dir(root), "forgetting.jsonl")
    with _jsonl.locked(path):
        rows = _jsonl.read_rows(path)
        current = None
        for row in rows:
            if row.get("target_id") == record_id and isinstance(row.get("forgotten"), bool):
                current = row["forgotten"]
        if current is forgotten:
            return
        sequence = len(rows)
        record = {"id": f"revocation:{sequence}", "target_id": record_id, "forgotten": forgotten, "sequence": sequence}
        _jsonl.append_row(path, {**record, "origin": bind(root, record)})


def provenance(root: str, record_id: str) -> dict:
    receipts = {}
    for row in _jsonl.read_rows(os.path.join(paths.memory_dir(root), "origins.jsonl")):
        if verify(root, row):
            receipts[row["record"].get("id")] = row
    missing: list[str] = []
    pending, visited, result = [record_id], set(), []
    while pending:
        item = pending.pop()
        if item in visited:
            continue
        visited.add(item)
        receipt = receipts.get(item)
        if receipt is None:
            missing.append(item)
            continue
        result.append(receipt)
        pending.extend(source_ids(receipt["record"]))
    return {
        "id": record_id,
        "receipts": result,
        "missing": sorted(missing),
        "complete": not missing,
        "blocked": lineage_blocked(root, record_id),
    }


def forgetting_certificate(root: str, record_id: str) -> dict:
    if not lineage_blocked(root, record_id):
        raise ValueError("record has no active forgetting revocation")
    ids = {
        row.get("record", {}).get("id")
        for row in _jsonl.read_rows(os.path.join(paths.memory_dir(root), "origins.jsonl"))
    }
    blocked = sorted(i for i in ids if isinstance(i, str) and lineage_blocked(root, i))
    record = {
        "id": "forget-certificate:" + record_id,
        "target_id": record_id,
        "kind": "local-forgetting-certificate",
        "blocked_records": blocked,
        "surfaces": ["fact-list", "evolution-search", "profile", "reflect", "derived-origin-gate"],
        "history_erased": False,
        "remote_erasure": False,
        "journal_sha256": __import__("hashlib")
        .sha256(origin._bytes({"events": _jsonl.read_rows(os.path.join(paths.memory_dir(root), "forgetting.jsonl"))}))
        .hexdigest(),
    }
    return {**record, "origin": bind(root, record)}


@contextmanager
def restricted_writer(principal: str, authority: str):
    current = WRITER.get()[1]
    if TRUST[current] < TRUST[authority]:
        authority = current
    with writer(principal, authority):
        yield


def record_class(record: dict) -> str:
    if record.get("record_kind") == "markdown-store":
        return "markdown-store"
    if "statement" in record and "category" in record:
        return "fact"
    if "context" in record and "solution" in record:
        return "trace"
    if "kind" in record and "data" in record and "revision" in record:
        return "control:" + record["kind"]
    return "journal"
