"""Root/store resolution — provider-agnostic, mirrors memory/attention/query.py's convention."""

from __future__ import annotations

import math
import os
import re
import sys
import time
from contextvars import ContextVar
from functools import lru_cache

__all__ = [
    "AGENT_TYPES",
    "AGENT_TYPE_RE",
    "GENERAL_AGENT_TYPE",
    "STARTER_DOMAINS",
    "SUGGESTED_AGENT_TYPES",
    "PathTraversalError",
    "enforce_boundary",
    "episodes_dir",
    "file_cache_identity",
    "index_path",
    "is_within_directory",
    "lessons_dir",
    "memory_dir",
    "replace_file",
    "resolve_root",
    "safe_prepare_output_path",
    "schemas_dir",
    "store_agent_type",
    "traces_dir",
    "warn_if_implicit_cwd_store",
]

GENERAL_AGENT_TYPE = "general"

SUGGESTED_AGENT_TYPES = ["code", "support", "sales", "hr", "marketing", "ops", "custom"]

AGENT_TYPES = SUGGESTED_AGENT_TYPES

AGENT_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

STARTER_DOMAINS = {
    "code": ["git-safety", "refactor", "testing", "subagents", "performance", "cuda-gpu", "other"],
    "support": ["escalation", "refunds", "troubleshooting", "tone", "known-issues"],
    "sales": ["objection-handling", "pricing", "qualification", "competitor", "follow-up"],
    "hr": ["screening", "compliance", "onboarding", "policy"],
    "marketing": ["messaging", "compliance", "channel", "brand-voice"],
    "ops": ["incident-response", "runbooks", "monitoring", "capacity"],
    "custom": ["other"],
    GENERAL_AGENT_TYPE: ["other"],
}


def resolve_root(explicit: str | None = None) -> str:
    """Resolve explicit destination, environment override, then current directory."""
    if explicit:
        return os.path.abspath(explicit)
    env_root = os.environ.get("UNIMEM_ROOT") or os.environ.get("JUSTDOIT_ROOT")
    if env_root:
        return os.path.abspath(env_root)
    cwd = os.getcwd()
    if os.path.isdir(os.path.join(cwd, "memory")):
        return cwd
    return cwd


def warn_if_implicit_cwd_store(explicit: str | None) -> None:
    """Warn when a write is about to materialize a new store in the cwd."""
    if explicit:
        return
    if os.environ.get("UNIMEM_ROOT") or os.environ.get("JUSTDOIT_ROOT"):
        return
    if os.path.isdir(os.path.join(os.getcwd(), "memory")):
        return
    print(
        "[unimem] warning: no store found (--dest not given, "
        "$UNIMEM_ROOT unset, no ./memory/ in cwd); "
        f"creating a new store at {os.getcwd()}. "
        "To use an existing store, pass --dest or set $UNIMEM_ROOT. "
        "To silence (intentional init here), run `unimem init` first.",
        file=sys.stderr,
    )


@lru_cache(maxsize=1)
def _windows_file_api():
    """Configured kernel32 metadata API and FILE_BASIC_INFO layout."""
    import ctypes
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
        ]

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [
            ("AllocationSize", ctypes.c_longlong),
            ("EndOfFile", ctypes.c_longlong),
            ("NumberOfLinks", wintypes.DWORD),
            ("DeletePending", ctypes.c_byte),
            ("Directory", ctypes.c_byte),
        ]

    class FileId128(ctypes.Structure):
        _fields_ = [("LowPart", ctypes.c_uint64), ("HighPart", ctypes.c_uint64)]

    class FileIdInfo(ctypes.Structure):
        _fields_ = [("VolumeSerialNumber", ctypes.c_uint64), ("FileId", FileId128)]

    class FileStatBasicInfo(ctypes.Structure):
        _fields_ = [
            ("FileId", ctypes.c_longlong),
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("AllocationSize", ctypes.c_longlong),
            ("EndOfFile", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
            ("ReparseTag", wintypes.DWORD),
            ("NumberOfLinks", wintypes.DWORD),
            ("DeviceType", wintypes.DWORD),
            ("DeviceCharacteristics", wintypes.DWORD),
            ("Reserved", wintypes.DWORD),
            ("VolumeSerialNumber", ctypes.c_uint64),
            ("FileId128", FileId128),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    get_by_name = getattr(kernel32, "GetFileInformationByName", None)
    if get_by_name is not None:
        get_by_name.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG]
        get_by_name.restype = wintypes.BOOL
    return ctypes, wintypes, kernel32, FileBasicInfo, FileStandardInfo, FileIdInfo, FileStatBasicInfo, get_by_name


def windows_handle_change_time_ns(handle: int) -> int | None:
    """Windows FILE_BASIC_INFO ChangeTime for an open OS handle.

    `os.utime` can restore LastWriteTime and Windows `st_ctime` is creation
    time, but ChangeTime is maintained by the filesystem and cannot be reset
    through the ordinary user-facing file-timestamp API.
    """
    if os.name != "nt":
        return None
    ctypes, _wintypes, kernel32, file_basic_info, _standard, _file_id, _stat_basic, _byname = _windows_file_api()
    info = file_basic_info()
    if not kernel32.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int((info.ChangeTime - 116444736000000000) * 100)


def _windows_long_path(path: str) -> str:
    value = os.fspath(path)
    if os.name != "nt" or value.startswith("\\\\?\\") or len(value) < 248:
        return value
    normalized = os.path.abspath(value).replace("/", "\\")
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    return "\\\\?\\" + normalized


def is_link_or_junction(path: str | os.PathLike[str]) -> bool:
    """Return True for POSIX/Windows symlinks and Windows NTFS junctions/reparse mounts."""
    value = os.fspath(path)
    if os.path.islink(value):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(value):
        return True
    if os.name == "nt":
        try:
            attrs = getattr(os.lstat(value), "st_file_attributes", 0)
        except OSError:
            return False
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    return False


def windows_file_change_time_ns(path: str) -> int | None:
    """Windows FILE_BASIC_INFO ChangeTime, or None off Windows.

    Cache validators use this metadata generation to detect same-size writes
    with restored mtimes without reading the file.
    """
    if os.name != "nt":
        return None
    ctypes, wintypes, kernel32, _basic, _standard, _file_id, _stat_basic, _byname = _windows_file_api()
    handle = kernel32.CreateFileW(
        _windows_long_path(path),
        0x80,  # FILE_READ_ATTRIBUTES
        0x7,  # share read/write/delete
        None,
        3,  # OPEN_EXISTING
        0x02000000,  # FILE_FLAG_BACKUP_SEMANTICS: files and directories alike
        None,
    )
    invalid = wintypes.HANDLE(-1).value
    if handle in (0, None, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return windows_handle_change_time_ns(handle)
    finally:
        kernel32.CloseHandle(handle)


def _windows_file_cache_identity(path: str) -> tuple[int, int, int, int, int]:
    """os.stat-equivalent identity plus ChangeTime through one Windows metadata query."""
    (
        ctypes,
        wintypes,
        kernel32,
        file_basic_info,
        file_standard_info,
        file_id_info,
        stat_basic_info,
        get_by_name,
    ) = _windows_file_api()
    epoch = 116444736000000000
    if get_by_name is not None:
        # Windows 11 24H2 can return the complete generation without opening a
        # handle. The name query reports a reparse point itself rather than its
        # target, so those rare paths use the handle query below to preserve
        # os.stat() follow-semantics.
        info = stat_basic_info()
        if get_by_name(_windows_long_path(path), 3, ctypes.byref(info), ctypes.sizeof(info)):
            if not info.FileAttributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                inode = info.FileId128.LowPart | (info.FileId128.HighPart << 64)
                return (
                    info.VolumeSerialNumber,
                    inode,
                    (info.LastWriteTime - epoch) * 100,
                    (info.ChangeTime - epoch) * 100,
                    info.EndOfFile,
                )
        else:
            error = ctypes.get_last_error()
            if error not in (1, 2, 3, 50, 87, 124):  # fallback when API is unsupported or path missing
                raise ctypes.WinError(error)
    handle = kernel32.CreateFileW(
        _windows_long_path(path),
        0x80,  # FILE_READ_ATTRIBUTES
        0x7,  # share read/write/delete
        None,
        3,  # OPEN_EXISTING
        0x02000000,  # FILE_FLAG_BACKUP_SEMANTICS: files and directories alike
        None,
    )
    invalid = wintypes.HANDLE(-1).value
    if handle in (0, None, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        basic = file_basic_info()
        standard = file_standard_info()
        file_id = file_id_info()
        for enum, info in ((0, basic), (1, standard), (18, file_id)):
            if not kernel32.GetFileInformationByHandleEx(handle, enum, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)
    inode = file_id.FileId.LowPart | (file_id.FileId.HighPart << 64)
    return (
        file_id.VolumeSerialNumber,
        inode,
        (basic.LastWriteTime - epoch) * 100,
        (basic.ChangeTime - epoch) * 100,
        standard.EndOfFile,
    )


def file_cache_identity(path: str, info: os.stat_result | None = None) -> tuple[int, int, int, int, int]:
    """A file generation suitable for exact source-cache validation.

    The tuple is device, inode, mtime, metadata-change time and size. On
    Windows the fourth element is FILE_BASIC_INFO.ChangeTime rather than
    creation time, so a same-size edit cannot hide behind a restored mtime.
    """
    if os.name == "nt":
        current = _windows_file_cache_identity(path)
        if info is None or not (info.st_dev or info.st_ino):
            return current
        # Preserve the caller's pinned stat identity while adding the metadata
        # generation Windows omits from it. If the path was replaced after that
        # stat, this deliberately becomes a mismatching hybrid rather than
        # validating the old bytes as the replacement generation.
        return (info.st_dev, info.st_ino, info.st_mtime_ns, current[3], info.st_size)
    stat_result = info if info is not None else os.stat(path)
    change_time = windows_file_change_time_ns(path)
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns if change_time is None else change_time,
        stat_result.st_size,
    )


def replace_file(source: str | os.PathLike[str], target: str | os.PathLike[str], *, timeout: float = 5.0) -> None:
    """Atomically replace a file, tolerating transient Windows replacement locks.

    Two writers can race even when each stages a unique temporary file: while
    one MoveFileEx replacement is in flight, another replacement of the same
    destination can receive ERROR_ACCESS_DENIED. POSIX atomically unlinks the
    old directory entry instead. Retry only that platform's transient sharing
    failure; the final error still surfaces unchanged.
    """
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("replace_file timeout must be finite and non-negative")
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(0.005)


def memory_dir(root: str) -> str:
    """Return the durable memory directory inside a store root."""
    return os.path.join(root, "memory")


def store_agent_type(root: str, default: str = GENERAL_AGENT_TYPE) -> str:
    """The agent_type this store was initialized with."""
    try:
        with open(index_path(root), encoding="utf-8") as fh:
            first = fh.readline()
    except OSError:
        return default
    _, sep, value = first.partition("agent_type:")
    if not sep:
        return default
    candidate = value.strip()
    if not candidate:
        return default
    if AGENT_TYPE_RE.match(candidate):
        return candidate
    print(
        f"[unimem] warning: memory/INDEX.md declares agent_type "
        f"{candidate!r}, which is not a valid slug ({AGENT_TYPE_RE.pattern}). "
        f"Using {default!r}. Fix the first line of {index_path(root)}.",
        file=sys.stderr,
    )
    return default


def lessons_dir(root: str) -> str:
    """Return the source lesson directory for a store."""
    return os.path.join(memory_dir(root), "lessons")


def episodes_dir(root: str) -> str:
    """Return the recorded episode directory for a store."""
    return os.path.join(memory_dir(root), "episodes")


def traces_dir(root: str) -> str:
    """Generic (non code-review-profile) Trace capture directory. See protocol/PROTOCOL.md."""
    return os.path.join(memory_dir(root), "traces")


def index_path(root: str) -> str:
    """Return the hierarchical memory index path for a store."""
    return os.path.join(memory_dir(root), "INDEX.md")


def schemas_dir() -> str:
    """The schemas bundled with the installed package (works even without a repo checkout)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "schemas")


class PathTraversalError(ValueError):
    """Raised when a candidate path resolves outside the allowed base directory boundary."""

    pass


def _canonical_realpath(path: str) -> str:
    resolved = os.path.realpath(os.path.abspath(path))
    if os.name == "nt":
        if resolved.startswith("\\\\?\\UNC\\"):
            resolved = "\\\\" + resolved[8:]
        elif resolved.startswith("\\\\?\\") and len(resolved) >= 6 and resolved[4].isalpha() and resolved[5] == ":":
            resolved = resolved[4:]
    return resolved


def _comparison_path(path: str) -> str:
    return os.path.normcase(path) if os.name == "nt" else path


def is_within_directory(base_dir: str, candidate_path: str) -> bool:
    """Return True if candidate_path strictly resides within base_dir (resolving symlinks)."""
    base_real = _canonical_realpath(str(base_dir))
    if not os.path.isabs(str(candidate_path)):
        candidate_full = os.path.join(base_real, str(candidate_path))
    else:
        candidate_full = str(candidate_path)
    candidate_real = _canonical_realpath(candidate_full)
    base_compare = _comparison_path(base_real)
    candidate_compare = _comparison_path(candidate_real)
    base_prefix = base_compare if base_compare.endswith(os.sep) else base_compare + os.sep
    return candidate_compare == base_compare or candidate_compare.startswith(base_prefix)


BOUNDARY_MEMO: ContextVar[dict[tuple, str] | None] = ContextVar("unimem_boundary_memo", default=None)
_BOUNDARY_BASE_KEY = object()


def enforce_boundary(base_dir: str, candidate_path: str, allow_within: bool = True) -> str:
    """Resolve a candidate path or raise PathTraversalError outside the boundary.

    Inside a batch scope (``BOUNDARY_MEMO`` set by a caller that snapshots one operation) a path that
    already passed is not resolved again; failures are never memoized and nothing is cached outside a scope.
    """
    if not base_dir:
        raise ValueError("base_dir must not be empty")
    if not candidate_path:
        raise ValueError("cannot read: candidate_path must not be empty")
    if "\x00" in str(base_dir) or "\x00" in str(candidate_path):
        raise ValueError("paths must not contain NUL bytes")
    memo = BOUNDARY_MEMO.get()
    memo_key = (str(base_dir), str(candidate_path), allow_within)
    if memo is not None and (known := memo.get(memo_key)) is not None:
        return known
    base_real = None
    base_key = (_BOUNDARY_BASE_KEY, str(base_dir))
    if memo is not None:
        base_real = memo.get(base_key)
    if base_real is None:
        base_real = _canonical_realpath(str(base_dir))
        if memo is not None:
            memo[base_key] = base_real
    resolved = _resolve_boundary(base_dir, candidate_path, allow_within, base_real=base_real)
    if memo is not None:
        memo[memo_key] = resolved
    return resolved


def _resolve_boundary(base_dir: str, candidate_path: str, allow_within: bool, *, base_real: str | None = None) -> str:
    base_real = base_real or _canonical_realpath(str(base_dir))

    if not os.path.isabs(str(candidate_path)):
        candidate_full = os.path.join(base_real, str(candidate_path))
    else:
        candidate_full = str(candidate_path)
    candidate_real = _canonical_realpath(candidate_full)

    base_compare = _comparison_path(base_real)
    candidate_compare = _comparison_path(candidate_real)
    base_prefix = base_compare if base_compare.endswith(os.sep) else base_compare + os.sep
    if allow_within:
        is_safe = (candidate_compare == base_compare) or candidate_compare.startswith(base_prefix)
    else:
        is_safe = candidate_compare == base_compare

    if not is_safe:
        raise PathTraversalError(
            f"cannot read: path traversal detected: {candidate_path!r} resolves outside boundary {base_dir!r}"
        )
    return candidate_real


def safe_prepare_output_path(out_path: str, allow_unlink_leaf: bool = True) -> str:
    """Validate and prepare a file path for safe writing without symlink write-through."""
    if not out_path:
        raise ValueError("Output path must not be empty")

    norm_path = os.path.abspath(str(out_path))
    parent_dir = os.path.dirname(norm_path)

    parts = []
    curr = parent_dir
    while True:
        parts.append(curr)
        parent = os.path.dirname(curr)
        if parent == curr:
            break
        curr = parent
    parts.reverse()

    for comp in parts:
        if comp == os.sep:
            continue
        if is_link_or_junction(comp):
            raise PathTraversalError(f"refusing to write through symlinked directory: {comp!r}")

    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir, exist_ok=True)
        if is_link_or_junction(parent_dir):
            raise PathTraversalError(f"refusing to write through symlinked directory: {parent_dir!r}")

    if is_link_or_junction(norm_path) or is_link_or_junction(str(out_path)):
        if allow_unlink_leaf:
            target_to_unlink = norm_path if is_link_or_junction(norm_path) else str(out_path)
            try:
                os.unlink(target_to_unlink)
            except OSError as exc:
                raise PathTraversalError(f"cannot remove leaf symlink at {out_path!r}: {exc}") from exc
        else:
            raise PathTraversalError(f"refusing to write through leaf symlink: {out_path!r}")

    return norm_path
