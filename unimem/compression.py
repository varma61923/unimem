"""Markdown compression ladder with preregistered adjacent and raw controls.

This is a separate fixed-horizon randomized experiment. It never changes the
Protocol 13.1 holdout or makes its experimental outputs billable.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import threading
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from typing import Any, Protocol, Sequence

from unimem import _jsonl, approval, memory_authority, memory_control, paths, policy

LEVELS = ("trace", "episode", "observation", "lesson", "skill", "directive")


@contextmanager
def _memoized_io():
    from unimem import frontier_protocol

    with frontier_protocol.memoized_paths():
        yield


class KVReuse(Protocol):
    """Optional self-hosted KV adapter; implementations live in provider extras."""

    def prepare(self, version: str, text: str) -> str: ...
    def invalidate(self, version: str) -> None: ...


def cache_prefix(
    items: Sequence[dict[str, Any]],
    *,
    pricing: dict[str, float] | None = None,
    max_churn: int = 2,
    minimum_value: float = 0.01,
) -> dict[str, Any]:
    """Deterministic approved, positive-value prefix before a provider breakpoint.

    Cache prices and latency rates are supplied by the deployment, never baked
    into the package. Dollar/latency numbers are estimates, not measured savings.
    Callers must pass already-governed candidates; this function does not retrieve.
    """
    from unimem import frontier_protocol as fp

    fp.count(len(items), 0, 256)
    fp.count(max_churn, 0, 1000)
    fp.number(minimum_value, 0, 1)
    accepted = []
    for item in items:
        fp.text(item["id"])
        fp.text(item["text"], "prefix memory", 64_000)
        value = fp.number(item.get("value", 0), -1, 1)
        churn = fp.count(item.get("churn", 0), 0, 100_000)
        if item.get("approved") is True and value >= minimum_value and churn <= max_churn:
            accepted.append({"id": item["id"], "text": item["text"]})
    accepted.sort(key=lambda item: item["id"])
    content = "\n\n".join("[" + item["id"] + "]\n" + item["text"].strip() for item in accepted)
    version = fp.digest(accepted)
    tokens = (len(content) + 3) // 4
    bill = {
        "estimated_tokens": tokens,
        "tokenizer": "four-character estimate",
        "savings_usd": None,
        "latency_savings_ms": None,
        "kind": "configuration-based estimate",
    }
    if pricing is not None:
        for name in ("uncached_per_million", "cached_per_million", "uncached_ms_per_token", "cached_ms_per_token"):
            fp.number(pricing[name], 0, 1e6, name)
        bill["savings_usd"] = tokens * (pricing["uncached_per_million"] - pricing["cached_per_million"]) / 1e6
        bill["latency_savings_ms"] = tokens * (pricing["uncached_ms_per_token"] - pricing["cached_ms_per_token"])
    return {
        "version": version,
        "text": content,
        "ids": [item["id"] for item in accepted],
        "placement": "before-provider-cache-breakpoint",
        "context_bill": bill,
    }


def proven_prefix(root: str, admitted: Sequence[dict[str, Any]], *, pricing: dict[str, float] | None = None) -> dict:
    """Build a prefix only from freshly approved, evidence-positive delivered lessons."""
    from unimem import evidence, frontmatter, lesson_admission, lesson_io

    positive = evidence.graduated(root)
    from unimem import frontier_protocol as fp

    history = fp.rows(lesson_io.revisions_log_path(root))
    rows = []
    for item in admitted:
        identity = item.get("slug", "")
        path = lesson_io.lesson_path(root, identity)
        if identity not in positive or path is None:
            continue
        fm, body = frontmatter.read(path)
        if body == item.get("body") and fm.get("approval_receipt") and lesson_admission.eligible(root, path, fm, body):
            changes = sum(lesson_io.canonical_slug(row["lesson"]) == identity for row in history)
            rows.append(
                {
                    "id": identity,
                    "text": body,
                    "value": positive[identity]["effect"],
                    "approved": True,
                    "churn": changes,
                }
            )
    prefix = cache_prefix(rows, pricing=pricing)
    from unimem import frontier_protocol as fp

    prefix["namespace"] = fp.digest({"store": os.path.realpath(root)})
    prefix["version"] = fp.digest({"namespace": prefix["namespace"], "content": prefix["version"]})
    if prefix["ids"]:
        from unimem import lineage

        record = {"id": "prefix-" + prefix["version"], "version": prefix["version"], "text": prefix["text"]}
        if record["id"] not in lineage.records(root):
            lineage.attest(root, record, fp.sign(root, record), inputs=prefix["ids"], operation="cache-prefix")
    return prefix


def _file(root):
    return os.path.join(paths.memory_dir(root), "compression-trials.jsonl")


class _CompressionEventLog:
    __slots__ = ("device", "inode", "offset", "guard", "rows", "mtime_ns", "ctime_ns", "signing_stamp")

    def __init__(self) -> None:
        self.device = self.inode = self.offset = 0
        self.mtime_ns = self.ctime_ns = 0
        self.guard = b""
        self.rows: list[dict] = []
        self.signing_stamp: tuple[tuple[int, int, int, int, int, int] | None, ...] | None = None


_EVENT_LOGS: OrderedDict[str, _CompressionEventLog] = OrderedDict()
_EVENT_LOGS_LOCK = threading.Lock()
_EVENT_LOGS_MAX = 16
MAX_EVENT_LOG_BYTES = 64 * 1024 * 1024
_EVENT_LOG_GUARD_BYTES = 64


def _parse_event_line(line: bytes) -> dict | None:
    try:
        text = line.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    try:
        row = json.loads(text)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _signing_stamp(root: str) -> tuple[tuple[int, int, int, int, int, int] | None, ...]:
    memory = paths.memory_dir(root)
    stamps: list[tuple[int, int, int, int, int, int] | None] = []
    for name in ("origin-signing.json", ".origin-key", ".origin-ed25519-key"):
        target = os.path.join(memory, name)
        try:
            info = os.lstat(target)
            identity = (
                (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
                if stat.S_ISLNK(info.st_mode)
                else paths.file_cache_identity(target, info)
            )
        except OSError:
            stamps.append(None)
        else:
            stamps.append((*identity, info.st_mode))
    return tuple(stamps)


def _event_rows(root: str, path: str) -> list[dict]:
    key = os.path.abspath(path)
    try:
        stat_info = os.stat(path)
        identity = paths.file_cache_identity(path, stat_info)
    except FileNotFoundError:
        with _EVENT_LOGS_LOCK:
            _EVENT_LOGS.pop(key, None)
        return []
    if stat_info.st_size > MAX_EVENT_LOG_BYTES:
        raise ValueError(f"compression event log exceeds the {MAX_EVENT_LOG_BYTES}-byte bound")
    signing_stamp = _signing_stamp(root)
    with _EVENT_LOGS_LOCK:
        index = _EVENT_LOGS.get(key)
        if (
            index is not None
            and (index.device, index.inode) == (stat_info.st_dev, stat_info.st_ino)
            and index.offset == stat_info.st_size
            and index.mtime_ns == identity[2]
            and index.ctime_ns == identity[3]
            and index.signing_stamp == signing_stamp
        ):
            _EVENT_LOGS.move_to_end(key)
            return list(index.rows)
    try:
        handle = open(path, "rb")
    except FileNotFoundError:
        with _EVENT_LOGS_LOCK:
            _EVENT_LOGS.pop(key, None)
        return []
    with handle, _EVENT_LOGS_LOCK:
        info = os.fstat(handle.fileno())
        if info.st_size > MAX_EVENT_LOG_BYTES:
            raise ValueError(f"compression event log exceeds the {MAX_EVENT_LOG_BYTES}-byte bound")
        index = _EVENT_LOGS.get(key)
        if index is not None:
            intact = (
                (index.device, index.inode) == (info.st_dev, info.st_ino)
                and info.st_size >= index.offset
                and index.signing_stamp == signing_stamp
            )
            if intact and index.offset:
                handle.seek(max(0, index.offset - len(index.guard)))
                intact = handle.read(len(index.guard)) == index.guard
            if not intact:
                index = None
        if index is None:
            index = _CompressionEventLog()
            index.device, index.inode = info.st_dev, info.st_ino
        handle.seek(index.offset)
        fresh = handle.read()
        committed = fresh[: fresh.rfind(b"\n") + 1]
        trailing = fresh[len(committed) :]
        added: list[dict] = []
        trailing_row: dict | None = None
        boundary_token = None if paths.BOUNDARY_MEMO.get() is not None else paths.BOUNDARY_MEMO.set({})
        try:
            for line in committed.splitlines(keepends=True):
                row = _parse_event_line(line)
                if row is None:
                    continue
                if not memory_authority.verify(
                    root, row.get("origin", {}), {k: v for k, v in row.items() if k != "origin"}
                ):
                    raise PermissionError("compression trial receipt invalid")
                added.append(row)
            trailing_row = _parse_event_line(trailing)
            if trailing_row is not None and not memory_authority.verify(
                root,
                trailing_row.get("origin", {}),
                {k: v for k, v in trailing_row.items() if k != "origin"},
            ):
                raise PermissionError("compression trial receipt invalid")
        finally:
            if boundary_token is not None:
                paths.BOUNDARY_MEMO.reset(boundary_token)
        index.rows.extend(added)
        index.offset += len(committed)
        if committed:
            index.guard = (index.guard + committed)[-_EVENT_LOG_GUARD_BYTES:]
        current_identity = paths.file_cache_identity(path, info)
        index.mtime_ns, index.ctime_ns = current_identity[2], current_identity[3]
        index.signing_stamp = signing_stamp
        _EVENT_LOGS[key] = index
        _EVENT_LOGS.move_to_end(key)
        while len(_EVENT_LOGS) > _EVENT_LOGS_MAX:
            _EVENT_LOGS.popitem(last=False)
        rows = list(index.rows)
        if trailing_row is not None:
            rows.append(trailing_row)
        return rows


def _events(root):
    rows = _event_rows(root, _file(root))
    return [row for row in rows if row["origin"]["authority"] == "operator"]


def _append(root, record):
    from unimem import frontier_protocol

    path = _file(root)
    signed = {**record, "origin": frontier_protocol.sign(root, record)}
    data = (json.dumps(signed, ensure_ascii=False) + "\n").encode("utf-8")
    with _jsonl.locked(path):
        _jsonl.append_row(path, signed)
        info = os.stat(path)
        key = os.path.abspath(path)
        signing_stamp = _signing_stamp(root)
        with _EVENT_LOGS_LOCK:
            index = _EVENT_LOGS.get(key)
            if index is None:
                return
            intact = (index.device, index.inode) == (info.st_dev, info.st_ino) and index.signing_stamp == signing_stamp
            if intact and index.offset == info.st_size - len(data):
                index.rows.append(signed)
                index.offset = info.st_size
                index.guard = (index.guard + data)[-_EVENT_LOG_GUARD_BYTES:]
                current_identity = paths.file_cache_identity(path, info)
                index.mtime_ns, index.ctime_ns = current_identity[2], current_identity[3]
            else:
                _EVENT_LOGS.pop(key, None)


def _source(root, source_id):
    from unimem import ttl
    from unimem.commands._traces import load_trace_instances

    trace = next((r for r in load_trace_instances(root) if r["id"] == source_id), None)
    if trace is None or not ttl.trace_is_live(trace):
        raise ValueError("compression requires live source traces")
    record = memory_authority.trace_record(trace)
    receipt = trace.get("extensions", {}).get("profile", {}).get("origin", {})
    if not memory_authority.permits_record(root, receipt, record) or not receipt:
        raise PermissionError("compression requires authenticated source traces")
    return {
        "id": source_id,
        "digest": policy.digest(record),
        "text": trace.get("context_text", "") + "\n" + trace.get("solution_text", ""),
        "scopes": trace.get("scopes", []),
    }


def propose(
    root: str,
    text: str,
    *,
    level: str,
    sources: list[str],
    parent: str = "",
    actor: str,
    applies_when: str,
    do_not_apply_when: str,
    deny_tools: list[str] | None = None,
) -> dict:
    from unimem import safety

    safety.assert_mutable(root, sources)
    if level not in LEVELS[1:] or not sources or not actor or not applies_when or not do_not_apply_when:
        raise ValueError("level, live sources, author and applicability bounds required")
    raw = [_source(root, sid) for sid in sorted(set(sources))]
    parent_row = None
    if LEVELS.index(level) > 1:
        parent_row = next((r for r in active(root) if r["id"] == parent), None)
        if parent_row is None or parent_row["data"]["level"] != LEVELS[LEVELS.index(level) - 1]:
            raise ValueError("promotion must compare against an active adjacent-level parent")
        if set(parent_row["data"]["sources"]) != set(sources):
            raise ValueError("adjacent parent must retain identical raw evidence")
    labels = sorted({scope for row in raw for scope in row["scopes"]})
    for tool in deny_tools or []:
        if not isinstance(tool, str) or not tool or len(tool) > 128:
            raise ValueError("invalid deny tool identifier")
    return memory_control.put(
        root,
        "compression",
        text,
        actor=actor,
        labels=labels,
        data={
            "level": level,
            "parent": parent,
            "status": "review",
            "sources": sorted(set(sources)),
            "source_digests": {r["id"]: r["digest"] for r in raw},
            "author": actor,
            "parent_sha256": policy.digest(parent_row) if parent_row else None,
            "applies_when": applies_when,
            "do_not_apply_when": do_not_apply_when,
            "deny_tools": deny_tools or [],
        },
    )


def active(root: str, *, context: list[str] | None = None) -> list[dict]:
    rows = memory_control.records(root, "compression")
    candidates = {r["id"]: r for r in rows if r["data"].get("status") == "active"}
    events = _events(root)
    log_sha256 = policy.digest(events) if candidates else ""
    admissions = [r for r in events if r["event"] == "admit"]
    evaluations: dict[str, dict] = {}

    def evaluated(experiment_id: str) -> dict:
        if experiment_id not in evaluations:
            evaluations[experiment_id] = _evaluate_events(events, experiment_id, log_sha256=log_sha256)
        return evaluations[experiment_id]

    valid: dict[str, dict] = {}
    for row in sorted(candidates.values(), key=lambda r: LEVELS.index(r["data"]["level"])):
        data = row["data"]
        admission = next(
            (r for r in admissions if r["proposal_id"] == row["id"] and r["admitted_sha256"] == policy.digest(row)),
            None,
        )
        if admission is None or admission["actor"] == data["author"]:
            continue
        admitted = evaluated(admission["experiment_id"])
        if admitted["verdict"] != "HELPS":
            continue
        revisions = {policy.digest(row), admitted["proposal_sha256"]}
        experiments = [
            r
            for r in events
            if r["event"] == "register" and r["proposal_id"] == row["id"] and r["proposal_sha256"] in revisions
        ]
        if any(evaluated(e["id"])["verdict"] == "HURTS" for e in experiments):
            continue
        if memory_authority.lineage_blocked(root, row["id"]):
            continue
        try:
            if any(_source(root, sid)["digest"] != digest for sid, digest in data["source_digests"].items()):
                continue
        except (ValueError, PermissionError):
            continue
        parent = data["parent"]
        if parent and (parent not in valid or policy.digest(valid[parent]) != data["parent_sha256"]):
            continue
        valid[row["id"]] = row
    return [r for r in valid.values() if context is None or memory_control.matches(r["scopes"], context)]


def register(root: str, proposal_id: str, *, trials: int = 300, seed: str | None = None) -> dict:
    if not memory_authority.is_operator():
        raise PermissionError("compression preregistration requires an operator")
    if isinstance(trials, bool) or not isinstance(trials, int) or not 90 <= trials <= 100000:
        raise ValueError("fixed horizon must be 90-100000 occasions")
    row = next((r for r in memory_control.records(root, "compression") if r["id"] == proposal_id), None)
    if row is None:
        raise ValueError("unknown compression proposal")
    raw = [_source(root, sid) for sid in row["data"]["sources"]]
    parent = next((r for r in active(root) if r["id"] == row["data"]["parent"]), None)
    if row["data"]["parent"] and not parent:
        raise ValueError("parent is no longer active")
    record = {
        "id": uuid.uuid4().hex,
        "event": "register",
        "proposal_id": proposal_id,
        "proposal_sha256": policy.digest(row),
        "trials": trials,
        "seed": seed or uuid.uuid4().hex,
        "contexts": {
            "candidate": row["text"],
            "parent": parent["text"] if parent else "\n".join(r["text"] for r in raw),
            "raw": "\n".join(r["text"] for r in raw),
        },
        "alpha": 0.05,
        "source_sha256": policy.digest(raw),
    }
    with _jsonl.locked(_file(root)):
        _append(root, record)
    return record


def next_trial(root: str, experiment_id: str) -> dict:
    if not memory_authority.is_operator():
        raise PermissionError("compression trial assignment requires an operator")
    with _memoized_io(), _jsonl.locked(_file(root)):
        events = _events(root)
        experiment = next((r for r in events if r["id"] == experiment_id and r["event"] == "register"), None)
        if experiment is None:
            raise ValueError("unknown compression experiment")
        index = sum(r["event"] == "assign" and r["experiment_id"] == experiment_id for r in events)
        if index >= experiment["trials"]:
            raise ValueError("preregistered trial budget exhausted")
        # Uniform pseudo-random assignment from the committed seed and index.
        arm_index = (
            int.from_bytes(hashlib.sha256((experiment["seed"] + "\0" + str(index)).encode()).digest(), "big") % 3
        )
        arm = ("candidate", "parent", "raw")[arm_index]
        record = {
            "id": uuid.uuid4().hex,
            "event": "assign",
            "experiment_id": experiment_id,
            "index": index,
            "arm": arm,
            "probability": 1 / 3,
            "context_sha256": policy.digest({"context": experiment["contexts"][arm]}),
        }
        _append(root, record)
        return {**record, "context": experiment["contexts"][arm]}


def outcome(root: str, trial_id: str, value: float):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 <= value <= 1
    ):
        raise ValueError("trial outcome must be finite in [0,1]")
    if not memory_authority.is_operator():
        raise PermissionError("compression trial outcomes require an operator")
    with _memoized_io(), _jsonl.locked(_file(root)):
        events = _events(root)
        if not any(r["id"] == trial_id and r["event"] == "assign" for r in events):
            raise ValueError("unknown trial")
        prior = next((r for r in events if r["id"] == trial_id and r["event"] == "outcome"), None)
        if prior:
            if prior["value"] != value:
                raise ValueError("trial outcome is immutable")
            return
        _append(root, {"id": trial_id, "event": "outcome", "value": value})


def _evaluate_events(events: list[dict], experiment_id: str, *, log_sha256: str | None = None) -> dict:
    experiment = next((r for r in events if r["id"] == experiment_id and r["event"] == "register"), None)
    if experiment is None:
        raise ValueError("unknown compression experiment")
    assigned = [r for r in events if r["event"] == "assign" and r["experiment_id"] == experiment_id]
    outcomes = {r["id"]: r["value"] for r in events if r["event"] == "outcome"}
    report = {
        "experiment_id": experiment_id,
        "billing_eligible": False,
        "verdict": "UNIDENTIFIED",
        "proposal_sha256": experiment["proposal_sha256"],
        "log_sha256": policy.digest(events) if log_sha256 is None else log_sha256,
    }
    if len(assigned) != experiment["trials"] or any(r["id"] not in outcomes for r in assigned):
        return {**report, "reason": "complete preregistered fixed horizon required"}
    groups = {arm: [outcomes[r["id"]] for r in assigned if r["arm"] == arm] for arm in ("candidate", "parent", "raw")}
    if any(len(v) < 30 for v in groups.values()):
        return {**report, "reason": "insufficient randomized arm support"}
    means = {arm: sum(v) / len(v) for arm, v in groups.items()}
    comparisons = {}
    for arm in ("parent", "raw"):
        radius = sum(math.sqrt(math.log(8 / experiment["alpha"]) / (2 * len(groups[a]))) for a in ("candidate", arm))
        effect = means["candidate"] - means[arm]
        comparisons[arm] = {"effect": effect, "ci_low": effect - radius, "ci_high": effect + radius}
    verdict = (
        "HELPS"
        if all(r["ci_low"] > 0 for r in comparisons.values())
        else "HURTS"
        if any(r["ci_high"] < 0 for r in comparisons.values())
        else "NO_MEASURABLE_EFFECT"
    )
    return {
        **report,
        "verdict": verdict,
        "comparisons": comparisons,
        "counts": {a: len(v) for a, v in groups.items()},
        "interval": "fixed-horizon Hoeffding, joint alpha .05",
    }


def evaluate(root: str, experiment_id: str) -> dict:
    return _evaluate_events(_events(root), experiment_id)


def review(root: str, proposal_id: str, experiment_id: str, *, actor: str, expected_revision: str) -> dict:
    if not memory_authority.is_operator():
        raise PermissionError("compression admission requires an operator")
    with _jsonl.locked(_file(root)):
        row = next((r for r in memory_control.records(root, "compression") if r["id"] == proposal_id), None)
        if row is None or row["revision"] != expected_revision:
            raise ValueError("compression revision changed")
        data = row["data"]
        approval.check(approval.load_policy(root), slug=proposal_id, approver=actor, authors=(data["author"],))
        if actor == data["author"]:
            raise PermissionError("compression reviewer must be independent")
        report = evaluate(root, experiment_id)
        if report["proposal_sha256"] != policy.digest(row):
            raise ValueError("trial evidence belongs to a different proposal revision")
        if report["verdict"] == "UNIDENTIFIED":
            raise ValueError(report["reason"])
        status = "active" if report["verdict"] == "HELPS" else "demoted"
        admitted = memory_control.put(
            root,
            "compression",
            row["text"],
            record_id=proposal_id,
            labels=row["scopes"],
            actor=actor,
            data={**data, "status": status, "experiment": report},
        )
        _append(
            root,
            {
                "id": uuid.uuid4().hex,
                "event": "admit",
                "proposal_id": proposal_id,
                "experiment_id": experiment_id,
                "actor": actor,
                "admitted_sha256": policy.digest(admitted),
            },
        )
        return admitted


def export_training(root: str, *, context: list[str] | None = None) -> dict:
    rows = active(root, context=context)
    examples = [
        {
            "prompt": r["data"]["applies_when"],
            "chosen": r["text"],
            "sources": r["data"]["sources"],
            "experiment": r["data"]["experiment"],
        }
        for r in rows
    ]
    return {"format": "evidence-linked-sft", "examples": examples, "training_performed": False}


def export_preferences(root: str, *, context: list[str] | None = None) -> dict:
    """DPO-style (prompt, chosen, rejected) pairs, each backed by a randomized comparison.

    Every registered compression trial randomizes a candidate against its
    adjacent parent and the raw source evidence. Where an arm comparison is
    decisive (its interval excludes zero), the better text is ``chosen`` and the
    worse ``rejected``, with the measured effect attached. Undecided
    comparisons yield nothing: a preference the evidence does not support is
    noise in a training set. Records or sources that were forgotten are left
    out. No training is performed.
    """
    pairs = []
    rows = {r["id"]: r for r in memory_control.records(root, "compression")}
    events = _events(root)
    log_sha256 = policy.digest(events)
    evaluations: dict[str, dict] = {}

    def evaluated(experiment_id: str) -> dict:
        if experiment_id not in evaluations:
            evaluations[experiment_id] = _evaluate_events(events, experiment_id, log_sha256=log_sha256)
        return evaluations[experiment_id]

    for experiment in (r for r in events if r["event"] == "register"):
        row = rows.get(experiment["proposal_id"])
        if (
            row is None
            or memory_authority.lineage_blocked(root, row["id"])
            or any(memory_authority.lineage_blocked(root, sid) for sid in row["data"]["sources"])
        ):
            continue
        if context is not None and not memory_control.matches(row["scopes"], context):
            continue
        report = evaluated(experiment["id"])
        for arm, comparison in (report.get("comparisons") or {}).items():
            if comparison["ci_low"] > 0:
                chosen, rejected = experiment["contexts"]["candidate"], experiment["contexts"][arm]
            elif comparison["ci_high"] < 0:
                chosen, rejected = experiment["contexts"][arm], experiment["contexts"]["candidate"]
            else:
                continue
            if chosen == rejected:
                continue
            pairs.append(
                {
                    "prompt": row["data"]["applies_when"],
                    "chosen": chosen,
                    "rejected": rejected,
                    "evidence": {
                        "experiment": experiment["id"],
                        "proposal": row["id"],
                        "level": row["data"]["level"],
                        "against": arm,
                        "effect": comparison["effect"],
                        "ci": [comparison["ci_low"], comparison["ci_high"]],
                        "counts": report.get("counts"),
                        "interval": report.get("interval"),
                        "randomized": True,
                    },
                }
            )
    return {"format": "evidence-linked-dpo", "pairs": pairs, "training_performed": False}
