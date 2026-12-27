"""Randomized-holdout arm assignment and its append-only log."""

from __future__ import annotations

import datetime
import json
import math
import os
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import SupportsIndex, SupportsInt

from unimem import _jsonl, experiment, frontmatter, lesson_io, paths

DEFAULT_SALT = "default"


CONFIG_NAME = "experiment.json"


def config_path(root: str) -> str:
    return os.path.join(paths.memory_dir(root), CONFIG_NAME)


@dataclass(frozen=True)
class ExperimentConfig:
    """One store's experiment settings, read by EVERY retriever."""

    rate: float = experiment.DEFAULT_HOLDOUT_RATE
    salt: str = DEFAULT_SALT
    detect: float = experiment.DEFAULT_PRACTICAL_EFFECT
    started_at: str = ""
    note: str = ""

    @property
    def running(self) -> bool:
        return self.rate > 0.0


def load_config(root: str) -> ExperimentConfig:
    """The store's experiment settings, or the defaults if none were set."""
    path = config_path(root)
    if not os.path.isfile(path):
        return ExperimentConfig()
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return ExperimentConfig()
        return ExperimentConfig(
            rate=_float_or(raw.get("rate"), experiment.DEFAULT_HOLDOUT_RATE),
            salt=str(raw.get("salt") or DEFAULT_SALT),
            detect=_float_or(raw.get("detect"), experiment.DEFAULT_PRACTICAL_EFFECT),
            started_at=str(raw.get("started_at") or ""),
            note=str(raw.get("note") or ""),
        )
    except (OSError, ValueError):
        return ExperimentConfig()


def configure(
    root: str,
    *,
    rate: float,
    detect: float = experiment.DEFAULT_PRACTICAL_EFFECT,
    note: str = "",
    salt: str | None = None,
) -> ExperimentConfig:
    """Start (or restart) this store's experiment. Returns the new settings."""
    if type(rate) not in (int, float) or not 0.0 <= rate < 1.0:
        raise ValueError(f"holdout rate must be in [0.0, 1.0), got {rate}")
    if type(detect) not in (int, float) or not 0.0 < detect < 1.0:
        raise ValueError(f"detectable effect must be in (0.0, 1.0), got {detect}")
    if salt is not None and not isinstance(salt, str):
        raise ValueError("experiment salt must be a string")
    if not isinstance(note, str):
        raise ValueError("experiment note must be a string")

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    config = ExperimentConfig(
        rate=rate,
        salt=salt or f"{now[:19].replace(':', '').replace('-', '')}-{uuid.uuid4().hex[:8]}-{rate:g}",
        detect=detect,
        started_at=now,
        note=note,
    )
    path = config_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with frontmatter.locked(path):
        # Readers do not take the writer lock. Publish complete settings in one
        # rename so a restart never briefly falls back to the default salt/rate,
        # and a failed write leaves the previous experiment usable.
        _jsonl.write_json(
            path,
            {
                "rate": config.rate,
                "salt": config.salt,
                "detect": config.detect,
                "started_at": config.started_at,
                "note": config.note,
            },
        )
    return config


def holdout_log_path(root: str) -> str:
    """Append-only record of every holdout assignment a retriever made."""
    return os.path.join(paths.memory_dir(root), "holdout_log.jsonl")


@dataclass(frozen=True)
class _AppendTailState:
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


_APPEND_TAIL_MAX = 256
_append_tail_cache: OrderedDict[str, _AppendTailState] = OrderedDict()
_append_tail_lock = threading.Lock()


def _tail_stamp(path: str, info: os.stat_result) -> _AppendTailState:
    try:
        change_time = paths.windows_file_change_time_ns(path)
    except OSError:
        change_time = None
    return _AppendTailState(
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns if change_time is None else change_time,
    )


def _ends_with_newline(path: str, info: os.stat_result) -> bool:
    """Whether the exact stamped file is row-terminated, memoized per append.

    Every writer through `_append_lines` terminates its payload, so once one
    stamped generation is known terminated the next append can use write-only
    mode. Update-mode `a+b` costs an order of magnitude more on Windows for a
    dirty append-only file. Replacement/truncation invalidates the stamp.
    """
    if not info.st_size:
        return True
    key = os.path.abspath(path)
    stamp = _tail_stamp(path, info)
    with _append_tail_lock:
        if _append_tail_cache.get(key) == stamp:
            _append_tail_cache.move_to_end(key)
            return True
    try:
        with open(path, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            terminated = fh.read(1) == b"\n"
    except OSError:
        return False
    if terminated:
        with _append_tail_lock:
            _append_tail_cache[key] = stamp
            _append_tail_cache.move_to_end(key)
            while len(_append_tail_cache) > _APPEND_TAIL_MAX:
                _append_tail_cache.popitem(last=False)
    return terminated


def _remember_terminated_append(path: str, info: os.stat_result) -> None:
    key = os.path.abspath(path)
    with _append_tail_lock:
        _append_tail_cache[key] = _tail_stamp(path, info)
        _append_tail_cache.move_to_end(key)
        while len(_append_tail_cache) > _APPEND_TAIL_MAX:
            _append_tail_cache.popitem(last=False)


def _append_lines(path: str, lines: list[str], durable: bool = True) -> tuple[int, bytes]:
    try:
        before = os.stat(path)
    except FileNotFoundError:
        before = None
    needs_newline = before is not None and not _ends_with_newline(path, before)
    payload = (("\n" if needs_newline else "") + "".join(line + "\n" for line in lines)).encode("utf-8")
    before_size = before.st_size if before is not None else 0
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "ab") as fh:
        try:
            fh.write(payload)
            fh.flush()
            if durable:
                os.fsync(fh.fileno())
        except BaseException:
            if before is not None:
                try:
                    os.ftruncate(fh.fileno(), before_size)
                except OSError:
                    pass
            raise
    after = os.stat(path)
    expected_end = before_size + len(payload)
    if after.st_size == expected_end:
        _remember_terminated_append(path, after)
    return after.st_size, payload


MAX_CONTEXT_CHARS = 64


def context_label(value: object) -> str:
    """A normalized occasion context label: trimmed, casefolded, printable, at most 64 characters.

    Empty means "no context". A label is a stratum, not free text, so anything longer
    or containing control characters is refused rather than silently truncated.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("context must be a string")
    label = " ".join(value.split()).casefold()
    if len(label) > MAX_CONTEXT_CHARS:
        raise ValueError(f"context must be at most {MAX_CONTEXT_CHARS} characters")
    if any(not ch.isprintable() for ch in label):
        raise ValueError("context must not contain control characters")
    return label


def plan_assignments(
    root: str,
    slugs: list[str],
    *,
    occasion_id: str,
    rate: float,
    salt: str,
    relevance: dict[str, float] | None = None,
    scorer: str = "",
    floor: float | None = None,
    revisions: dict[str, str | None] | None = None,
    durable: bool = True,
    context: str = "",
) -> tuple[set[str], list[dict]]:
    """Freeze deterministic arms and schedule metadata without claiming delivery.

    `context` is a short pre-treatment label for the occasion (an agent type, a task
    family). A causal-gate schedule may set a different rate per context; the label
    is logged so every rate can be re-checked against the schedule that set it.
    """
    from unimem import allocation, safety
    from unimem import frontier_protocol as fp

    fp.count(len(slugs), 0, 256, "assignment batch")
    for slug in slugs:
        fp.text(slug, "lesson")
    fp.text(occasion_id, "occasion")
    fp.number(rate, 0, 1, "holdout rate")

    context = context_label(context)
    # Hazards are not experimental units; do not log a fictitious propensity.
    hazards = safety.protected(root)
    slugs = [slug for slug in slugs if slug not in hazards]
    from unimem import writer_holdout

    slugs, writer_masked = writer_holdout.partition(root, slugs, occasion_id)
    moment = datetime.datetime.now(datetime.timezone.utc)
    schedule = allocation.active(root, salt, moment)
    rates = {s: (schedule.rate_for(s, context) if schedule is not None else rate) for s in slugs}
    withheld = {s for s in slugs if experiment.is_held_out(s, occasion_id, rates[s], salt)}
    now = moment.isoformat()

    rows: list[dict] = []
    for rank, slug in enumerate(slugs, start=1):
        row = {
            "occasion_id": occasion_id,
            "lesson": slug,
            "injected": slug not in withheld,
            "rate": rates[slug],
            "salt": salt,
            "at": now,
            "rank": rank,
            "revision": (
                revisions[slug]
                if revisions is not None and slug in revisions
                else lesson_io.revision_for_slug(root, slug)
            ),
        }
        if relevance is not None and slug in relevance:
            row["relevance"] = round(float(relevance[slug]), 6)
        if scorer:
            row["scorer"] = scorer
        if floor is not None:
            row["floor"] = float(floor)
        if schedule is not None:
            row["schedule"] = schedule.digest[:16]
        if context:
            row["context"] = context
        rows.append(row)
    return withheld | writer_masked, rows


def assign_and_log(
    root: str,
    slugs: list[str],
    *,
    occasion_id: str,
    rate: float,
    salt: str,
    relevance: dict[str, float] | None = None,
    scorer: str = "",
    floor: float | None = None,
    revisions: dict[str, str | None] | None = None,
    durable: bool = True,
    context: str = "",
) -> set[str]:
    """Decide and persist assignments; all legacy callers keep their existing behavior."""
    from unimem import frontier_protocol as fp

    with fp.memoized_paths():
        withheld, rows = plan_assignments(
            root,
            slugs,
            occasion_id=occasion_id,
            rate=rate,
            salt=salt,
            relevance=relevance,
            scorer=scorer,
            floor=floor,
            revisions=revisions,
            durable=durable,
            context=context,
        )
        path = holdout_log_path(root)
        with frontmatter.locked(path):
            _append_lines(path, [json.dumps(row) for row in rows], durable)
        if rows:
            from unimem import transparency_log

            transparency_log.append(
                root,
                "holdout-assignment",
                {"occasion_id": occasion_id, "assignments": {row["lesson"]: fp.digest(row) for row in rows}},
                durable=durable,
                receipt=False,
            )
        return withheld


def outcomes_log_path(root: str) -> str:
    """Append-only record of task outcomes reported by occasion id."""
    return os.path.join(paths.memory_dir(root), "occasion_outcomes.jsonl")


class ConflictingOutcome(ValueError):
    """An occasion's outcome was reported twice with different answers."""


def _parse_outcome_line(line: bytes | str, out: dict[str, bool]) -> None:
    try:
        row = json.loads(line)
    except ValueError:
        return
    if not isinstance(row, dict):
        return
    occasion, succeeded = row.get("occasion_id"), row.get("succeeded")
    if isinstance(occasion, str) and occasion and isinstance(succeeded, bool):
        out[occasion] = succeeded


_TAIL_CHECK = 64


@dataclass
class _OutcomeCache:
    identity: tuple
    offset: int = 0
    tail: bytes = b""
    outcomes: dict = field(default_factory=dict)
    metadata: tuple = ()


def _outcome_metadata(path: str, info: os.stat_result) -> tuple:
    try:
        change_time = paths.windows_file_change_time_ns(path)
    except OSError:
        change_time = None
    return (info.st_mtime_ns, info.st_ctime_ns, change_time)


_MAX_CACHED_ROOTS = 128
_outcome_cache: OrderedDict[str, _OutcomeCache] = OrderedDict()
_outcome_cache_lock = threading.Lock()


def clear_root_caches(root: str) -> None:
    """Forget assignment and outcome rows for a store that is being removed."""
    with _outcome_cache_lock:
        _outcome_cache.pop(outcomes_log_path(root), None)
    with _log_cache_lock:
        _log_cache.pop(holdout_log_path(root), None)


def _outcomes_shared(path: str) -> dict[str, bool]:
    try:
        st = os.stat(path)
    except OSError:
        return {}
    identity = (st.st_dev, st.st_ino)
    metadata = _outcome_metadata(path, st)
    with _outcome_cache_lock:
        cache = _outcome_cache.get(path)
        if (
            cache is not None
            and cache.identity == identity
            and cache.metadata == metadata
            and cache.offset == st.st_size
        ):
            _outcome_cache.move_to_end(path)
            return dict(cache.outcomes)
        with open(path, "rb") as fh:
            valid = cache is not None and cache.identity == identity and st.st_size >= cache.offset
            if valid and cache is not None and cache.tail:
                fh.seek(cache.offset - len(cache.tail))
                valid = fh.read(len(cache.tail)) == cache.tail
            if not valid or cache is None:
                cache = _OutcomeCache(identity=identity)
                _outcome_cache[path] = cache
            fh.seek(cache.offset)
            chunk = fh.read()
        _outcome_cache.move_to_end(path)
        while len(_outcome_cache) > _MAX_CACHED_ROOTS:
            _outcome_cache.popitem(last=False)
        whole = chunk.rfind(b"\n") + 1
        for line in chunk[:whole].splitlines():
            _parse_outcome_line(line, cache.outcomes)
        if whole:
            cache.offset += whole
            cache.tail = (cache.tail + chunk[:whole])[-_TAIL_CHECK:]
        cache.metadata = metadata
        pending = chunk[whole:]
        if not pending.strip():
            return dict(cache.outcomes)
        merged = dict(cache.outcomes)
    _parse_outcome_line(pending, merged)
    return merged


def _note_outcome_append(path: str, occasion_id: str, succeeded: bool, payload: bytes) -> None:
    """Fold our own locked append into the incremental reader when it is contiguous.

    A torn prior row is deliberately not folded here: the newline we prepend can
    commit that row too, so the next reader must parse the whole previously
    uncommitted region rather than only this outcome.
    """
    try:
        info = os.stat(path)
    except OSError:
        return
    expected_start = info.st_size - len(payload)
    with _outcome_cache_lock:
        cache = _outcome_cache.get(path)
        if cache is None:
            cache = _OutcomeCache(identity=(info.st_dev, info.st_ino))
            _outcome_cache[path] = cache
        if cache.identity != (info.st_dev, info.st_ino) or cache.offset != expected_start:
            _outcome_cache.pop(path, None)
            return
        cache.outcomes[occasion_id] = succeeded
        cache.offset = info.st_size
        cache.metadata = _outcome_metadata(path, info)
        cache.tail = (cache.tail + payload)[-_TAIL_CHECK:]
        _outcome_cache.move_to_end(path)
        while len(_outcome_cache) > _MAX_CACHED_ROOTS:
            _outcome_cache.popitem(last=False)


def read_outcomes(root: str) -> dict[str, bool]:
    return _outcomes_shared(outcomes_log_path(root))


def record_outcome(
    root: str,
    occasion_id: str,
    succeeded: bool,
    durable: bool = True,
    *,
    secondary_metrics: dict[str, float | bool] | None = None,
) -> bool:
    """Record whether the task on `occasion_id` succeeded."""
    if not isinstance(occasion_id, str) or not occasion_id.strip():
        raise ValueError("occasion_id must be a non-empty string")
    from unimem import frontier_protocol as fp

    fp.text(occasion_id, "occasion")
    if not isinstance(succeeded, bool):
        raise TypeError(f"succeeded must be a bool, got {type(succeeded).__name__}")
    from unimem import _jsonl, rewards

    with fp.memoized_paths():
        path = outcomes_log_path(root)
        with _jsonl.locked(path):
            commitment = rewards.committed_outcome(root, occasion_id)
            if commitment is not None and commitment is not succeeded:
                raise ConflictingOutcome(
                    f"occasion {occasion_id!r} already has a committed reward; refusing to change it"
                )
            existing = _outcomes_shared(path).get(occasion_id)
            if existing is not None:
                if existing == succeeded:
                    if secondary_metrics is not None:
                        from unimem import sycophancy_io

                        sycophancy_io.record_metrics(root, occasion_id, secondary_metrics)
                    return False
                raise ConflictingOutcome(
                    f"occasion {occasion_id!r} is already recorded as "
                    f"{'succeeded' if existing else 'failed'}; refusing to change it"
                )
            if secondary_metrics is not None:
                from unimem import sycophancy_io

                sycophancy_io.record_metrics(root, occasion_id, secondary_metrics)
            now = datetime.datetime.now(datetime.timezone.utc).isoformat()
            _end, appended = _append_lines(
                path,
                [json.dumps({"occasion_id": occasion_id, "succeeded": succeeded, "at": now})],
                durable,
            )
            _note_outcome_append(path, occasion_id, succeeded, appended)
        from unimem import transparency_log

        transparency_log.append(
            root,
            "holdout-outcome",
            {"occasion_id": occasion_id, "succeeded": succeeded},
            durable=durable,
            receipt=False,
        )
        from unimem import otel_memory

        otel_memory.outcome(root, occasion_id)
        return True


@dataclass(frozen=True)
class LogRecord:
    lesson: str
    occasion_id: str
    injected: bool
    rate: float
    salt: str
    at: datetime.datetime | None
    revision: str | None = None
    relevance: float | None = None
    rank: int | None = None
    scorer: str | None = None
    floor: float | None = None
    schedule: str | None = None
    context: str | None = None


def _parse_log_line(line: str) -> LogRecord | None:
    line = line.strip()
    try:
        raw = json.loads(line)
        lesson = str(raw["lesson"])
        occasion_id = str(raw["occasion_id"])
        injected_raw = raw["injected"]
        if not isinstance(injected_raw, bool):
            return None
        injected = injected_raw
    except (ValueError, KeyError, TypeError):
        return None
    at = None
    if raw.get("at"):
        try:
            text = str(raw["at"]).strip()
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"
            at = datetime.datetime.fromisoformat(text)
            if at.tzinfo is None:
                at = at.replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            at = None
    return LogRecord(
        lesson=lesson,
        occasion_id=occasion_id,
        injected=injected,
        rate=_float_or(raw.get("rate"), experiment.DEFAULT_HOLDOUT_RATE),
        salt=str(raw.get("salt") or DEFAULT_SALT),
        at=at,
        revision=(str(raw["revision"]) if raw.get("revision") else None),
        relevance=_opt_float(raw.get("relevance")),
        rank=_opt_int(raw.get("rank")),
        scorer=(str(raw["scorer"]) if raw.get("scorer") else None),
        floor=_opt_float(raw.get("floor")),
        schedule=(str(raw["schedule"]) if raw.get("schedule") else None),
        context=(str(raw["context"]) if raw.get("context") else None),
    )


@dataclass
class _LogCache:
    identity: tuple
    offset: int = 0
    tail: bytes = b""
    records: list = field(default_factory=list)
    corrupt: int = 0


_log_cache: OrderedDict[str, _LogCache] = OrderedDict()
_log_cache_lock = threading.Lock()


def _reset_caches_after_fork() -> None:
    global _outcome_cache_lock, _log_cache_lock
    _outcome_cache_lock = threading.Lock()
    _log_cache_lock = threading.Lock()
    _outcome_cache.clear()
    _log_cache.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_caches_after_fork)


def read_log(root: str) -> tuple[list[LogRecord], int]:
    """Every assignment ever logged, plus a count of unparseable lines."""
    path = holdout_log_path(root)
    try:
        st = os.stat(path)
    except OSError:
        return [], 0
    identity = (st.st_dev, st.st_ino)
    with _log_cache_lock:
        cache = _log_cache.get(path)
        with open(path, "rb") as fh:
            valid = cache is not None and cache.identity == identity and st.st_size >= cache.offset
            if valid and cache is not None and cache.tail:
                fh.seek(cache.offset - len(cache.tail))
                valid = fh.read(len(cache.tail)) == cache.tail
            if not valid or cache is None:
                cache = _LogCache(identity=identity)
                _log_cache[path] = cache
            fh.seek(cache.offset)
            chunk = fh.read()
        _log_cache.move_to_end(path)
        while len(_log_cache) > _MAX_CACHED_ROOTS:
            _log_cache.popitem(last=False)
        whole = chunk.rfind(b"\n") + 1
        for raw_line in chunk[:whole].decode("utf-8", errors="replace").split("\n"):
            if not raw_line.strip():
                continue
            record = _parse_log_line(raw_line)
            if record is None:
                cache.corrupt += 1
            else:
                cache.records.append(record)
        if whole:
            cache.offset += whole
            cache.tail = (cache.tail + chunk[:whole])[-_TAIL_CHECK:]
        records, corrupt = list(cache.records), cache.corrupt
    pending = chunk[whole:].decode("utf-8", errors="replace")
    if pending.strip():
        record = _parse_log_line(pending)
        if record is None:
            corrupt += 1
        else:
            records.append(record)
    return records, corrupt


def injected_slugs_for_occasion(root: str, occasion_id: str) -> set[str]:
    if not occasion_id:
        return set()
    records, _corrupt = read_log(root)
    return {r.lesson for r in records if r.occasion_id == occasion_id and r.injected}


def _opt_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def _opt_int(value: object) -> int | None:
    if value is None:
        return None
    if not isinstance(value, (str, bytes, bytearray, SupportsInt, SupportsIndex)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _float_or(value: object, default: float) -> float:
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return out
