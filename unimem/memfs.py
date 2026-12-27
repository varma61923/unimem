"""Memory as a versioned filesystem: a store that is its own git repository gets
validation before every commit, a repair for merge conflicts in its append-only
files, and signed handoffs that let one agent pass a known memory state to another."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass, field

from unimem import memory_git, paths
from unimem.configuration import getenv as _configuration_getenv

CONFIG = "memfs.json"
DEFAULTS = {"max_file_bytes": 5 * 1024 * 1024, "max_files": 50_000, "max_lesson_chars": 20_000, "scan_secrets": True}
GITIGNORE = """# unimem: derived or transient files
*.db-wal
*.db-shm
*.lock
attention/index.npz
attention/*.bin
embeddings-*.db
jobs.db
.handoff_key
.origin-key
.origin-ed25519-key
attachments.jsonl
"""
KEY_FILE = ".handoff_key"
TEXT_SUFFIXES = (".md", ".jsonl", ".json", ".yaml", ".yml", ".txt")
_CONFLICT = re.compile(r"^<<<<<<< [^\n]*\n(.*?)^=======\n(.*?)^>>>>>>> [^\n]*\n?", re.S | re.M)


class MemfsError(RuntimeError):
    """A memory filesystem operation that cannot proceed."""


def config(root: str) -> dict:
    path = os.path.join(paths.memory_dir(root), CONFIG)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return dict(DEFAULTS)
    except (OSError, ValueError) as exc:
        raise MemfsError(f"{path}: {exc}") from None
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}


def _git(root: str, *args: str, check: bool = True) -> str:
    ok, out, err = memory_git._run_git(list(args), root)
    if not ok and check:
        raise MemfsError(err.strip() or f"git {' '.join(args)} failed")
    return out


def require_repo(root: str) -> None:
    if not memory_git.owns_repo(root):
        raise MemfsError(
            "this store is not its own git repository; run `unimem memory init` (or `unimem init --git`) first"
        )


def init(root: str) -> dict:
    """Make the store its own repository, ignore derived files, install the hook."""
    if memory_git.is_repo(root) and not memory_git.owns_repo(root):
        raise MemfsError("the store is inside another git repository; keep it in its own directory")
    status = memory_git.init_repo(root)
    if not status.get("ok"):
        raise MemfsError(status.get("error", "git init failed"))
    ignore = os.path.join(root, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as fh:
            fh.write(GITIGNORE)
    hook = install_hook(root)
    commit = memory_git.commit_all(root, "unimem: version memory")
    if not commit.get("ok"):
        raise MemfsError(commit.get("error", "git commit failed"))
    return {"root": root, "hook": hook, "committed": commit.get("committed", False)}


def install_hook(root: str) -> str:
    """A pre-commit hook that validates staged memory files and refuses a bad commit."""
    hooks = _git(root, "rev-parse", "--git-path", "hooks").strip()
    if not os.path.isabs(hooks):
        hooks = os.path.join(root, hooks)
    os.makedirs(hooks, exist_ok=True)
    path = os.path.join(hooks, "pre-commit")
    prefix = shlex.quote(sys.executable)
    env_line = ""
    if not getattr(sys, "frozen", False):
        prefix += " -m unimem.cli"
        package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env_line = f'export PYTHONPATH="${{PYTHONPATH:+${{PYTHONPATH}}{os.pathsep}}}"{shlex.quote(package_root)}\n'
    script = (
        "#!/bin/sh\n# installed by unimem: validate memory before it is committed\n"
        f"{env_line}"
        f"exec {prefix} memory validate --staged --dest {shlex.quote(os.path.abspath(root))}\n"
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(script)
    os.chmod(path, 0o700)  # nosec B103 - git hook executable by owner only
    return path


# --- validation -------------------------------------------------------------------


@dataclass
class Report:
    checked: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _memory_files(root: str) -> list[str]:
    base = paths.memory_dir(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        out += [os.path.join(dirpath, f) for f in filenames if not f.startswith(".")]
    return out


def _staged(root: str) -> list[str]:
    ok, raw, err = memory_git._run_git_bytes(
        ["-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--diff-filter=ACM", "-z"],
        root,
    )
    if not ok:
        raise MemfsError(err.decode("utf-8", "replace").strip() or "git diff --cached failed")
    names = [chunk.decode("utf-8", "surrogateescape") for chunk in raw.split(b"\x00") if chunk]
    return [os.path.join(root, n.replace("/", os.sep)) for n in names]


def _staged_blob(root: str, rel: str, limit: int) -> tuple[bool, int, str]:
    """Read staged index mode and UTF-8 content directly from the Git object database."""
    git_rel = rel.replace(os.sep, "/")
    ok, ls_out, _ = memory_git._run_git_bytes(["ls-files", "-s", "-z", "--", git_rel], root)
    if ok and ls_out:
        header = ls_out.split(b"\x00", 1)[0].split(b"\t", 1)[0].decode("ascii", "replace")
        mode = header.split(" ", 1)[0] if header else ""
        if mode == "120000":
            return True, 0, ""
    ok_size, size_out, _ = memory_git._run_git(["cat-file", "-s", f":{git_rel}"], root)
    if not ok_size:
        raise MemfsError(f"cannot stat staged object :{git_rel}")
    size = int(size_out.strip())
    if size > limit:
        return False, size, ""
    ok_cat, raw_bytes, err = memory_git._run_git_bytes(["cat-file", "-p", f":{git_rel}"], root)
    if not ok_cat:
        raise MemfsError(err.decode("utf-8", "replace").strip() or f"cannot read staged object :{git_rel}")
    return False, size, raw_bytes.decode("utf-8")


def validate(root: str, files: list[str] | None = None, *, staged: bool = False) -> Report:
    """Check memory files against the store's limits: sizes, counts, parseable JSONL
    and lesson frontmatter, conflict markers, and credentials in text files."""
    from unimem import frontmatter, memory_guard

    cfg = config(root)
    report = Report()
    every = _memory_files(root)
    if len(every) > cfg["max_files"]:
        report.problems.append(f"memory/ holds {len(every)} files; the limit is {cfg['max_files']}")
    for path in every if files is None else files:
        rel = os.path.relpath(path, root)
        if staged:
            try:
                is_symlink, size, text = _staged_blob(root, rel, cfg["max_file_bytes"])
            except (MemfsError, UnicodeDecodeError, ValueError) as exc:
                report.problems.append(f"{rel}: unreadable staged blob ({exc})")
                continue
            report.checked += 1
            if is_symlink:
                report.problems.append(f"{rel}: symbolic links are not allowed in staged memory")
                continue
            if size > cfg["max_file_bytes"]:
                report.problems.append(f"{rel}: {size} bytes; the limit is {cfg['max_file_bytes']}")
                continue
        else:
            if os.path.islink(path):
                report.checked += 1
                report.problems.append(f"{rel}: symbolic links are not allowed in memory")
                continue
            if not os.path.isfile(path):
                continue
            report.checked += 1
            size = os.path.getsize(path)
            if size > cfg["max_file_bytes"]:
                report.problems.append(f"{rel}: {size} bytes; the limit is {cfg['max_file_bytes']}")
                continue
            if not path.endswith(TEXT_SUFFIXES):
                continue
            try:
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
            except (OSError, UnicodeDecodeError) as exc:
                report.problems.append(f"{rel}: unreadable ({exc})")
                continue
        if not path.endswith(TEXT_SUFFIXES):
            continue
        if _CONFLICT.search(text):
            report.problems.append(f"{rel}: unresolved merge conflict (run `unimem memory repair`)")
            continue
        if path.endswith(".jsonl"):
            for n, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    try:
                        json.loads(line)
                    except ValueError:
                        report.problems.append(f"{rel}:{n}: not a JSON object")
                        break
        elif path.endswith(".json"):
            try:
                json.loads(text)
            except ValueError as exc:
                report.problems.append(f"{rel}: invalid JSON ({exc})")
        elif path.endswith(".md") and os.sep + "lessons" + os.sep in path:
            try:
                fm, body = frontmatter.parse_content(text, source=rel) if staged else frontmatter.read(path)
            except frontmatter.FrontmatterError as exc:
                report.problems.append(f"{rel}: {exc}")
                continue
            if len(body) > cfg["max_lesson_chars"]:
                report.problems.append(f"{rel}: lesson body {len(body)} chars; the limit is {cfg['max_lesson_chars']}")
        if cfg["scan_secrets"]:
            high = [
                f
                for f in memory_guard.scan_text(text, rel)
                if f.category == memory_guard.CATEGORY_SECRET and f.blocking
            ]
            if high:
                report.problems.append(f"{rel}: looks like it contains a credential ({high[0].label})")
    return report


# --- history -------------------------------------------------------------------------


def status(root: str) -> dict:
    require_repo(root)
    lines = [ln for ln in _git(root, "status", "--porcelain", "--", ".").splitlines() if ln.strip()]
    return {"head": memory_git.head_hash(root), "changed": [ln[3:] for ln in lines]}


def commit(root: str, message: str, *, verify: bool = True) -> dict:
    require_repo(root)
    if verify:
        report = validate(root)
        if not report.ok:
            raise MemfsError("validation failed:\n  " + "\n  ".join(report.problems))
        result = memory_git.commit_all(root, message)
        if not result.get("ok"):
            raise MemfsError(result.get("error", "git commit failed"))
        return result
    _git(root, "add", "-A", "--", ".")
    if not _git(root, "status", "--porcelain", "--", ".").strip():
        return {"ok": True, "committed": False, "reason": "clean"}
    _git(root, "commit", "-q", "--no-verify", "-m", (message or "").strip() or "unimem: snapshot")
    return {"ok": True, "committed": True, "commit": memory_git.head_hash(root)}


# A revision name for git's argv. It may not start with "-": git would read
# "--ext-diff" or "--no-index" as an option rather than a revision (CWE-88).
_REVISION = re.compile(r"(?!-)[A-Za-z0-9._/~^-]{1,80}")


def diff(root: str, rev: str | None = None) -> str:
    require_repo(root)
    if rev and not _REVISION.fullmatch(rev):
        raise MemfsError(f"not a revision: {rev!r}")
    return _git(root, "diff", "--stat", "--patch", *([rev] if rev else []), "--", "memory")


def restore(root: str, rev: str) -> dict:
    """Put memory/ back to how it was at `rev`, as a new commit; history is kept."""
    require_repo(root)
    if not _REVISION.fullmatch(rev or ""):
        raise MemfsError(f"not a revision: {rev!r}")
    full = _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    _git(root, "restore", "--source", full, "--staged", "--worktree", "--", "memory")
    return memory_git.commit_all(root, f"unimem: restore memory to {full[:12]}")


# --- conflict repair -------------------------------------------------------------------


_CHAINED_JSONL_FIELDS = frozenset(
    {"previous", "previous_hash", "prev_hash", "sequence", "seq", "chain_hash", "entry_hash"}
)


def _is_chained_jsonl_text(text: str) -> bool:
    """Return True if any JSONL row carries hash-chain or sequence fields."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("<<<<<<<", "=======", ">>>>>>>")):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if any(k in obj for k in _CHAINED_JSONL_FIELDS):
            return True
        record = obj.get("record")
        if isinstance(record, dict) and any(k in record for k in _CHAINED_JSONL_FIELDS):
            return True
    return False


def _atomic_write_text(target: str, content: str, *, mode: int | None = None) -> None:
    """Write text to a temp file in the target directory and replace target atomically."""
    import tempfile

    parent = os.path.dirname(os.path.abspath(target))
    prefix = f".{os.path.basename(target)}."
    fd, tmp_path = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _read_regular_utf8(path: str) -> str | None:
    """Read a regular non-symlink UTF-8 file, returning None if skipped or unreadable."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        with os.fdopen(fd, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _merge_jsonl(ours: str, theirs: str) -> str:
    rows, order = {}, []
    for line in ours.splitlines() + theirs.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        key = (obj.get("id") or obj.get("key")) if isinstance(obj, dict) and (obj.get("id") or obj.get("key")) else line
        if key not in rows:
            order.append(key)
        rows[key] = line
    return "\n".join(rows[k] for k in order) + "\n"


def repair(root: str) -> dict:
    """Resolve merge conflicts in memory files. Append-only keyed JSONL takes the union
    of both sides (a row with the same id keeps the later side); hash-chained or sequenced
    JSONL and any other file keep our side and park theirs beside it as <name>.theirs."""
    repaired, parked, resolved = [], [], []
    for path in _memory_files(root):
        if not path.endswith(TEXT_SUFFIXES) or os.path.islink(path):
            continue
        text = _read_regular_utf8(path)
        if text is None or not _CONFLICT.search(text):
            continue
        try:
            file_mode = os.lstat(path).st_mode & 0o777
        except OSError:
            file_mode = None
        rel = os.path.relpath(path, root)
        if path.endswith(".jsonl") and not _is_chained_jsonl_text(text):
            merged = _CONFLICT.sub(lambda m: _merge_jsonl(m.group(1), m.group(2)), text)
            merged = _merge_jsonl(merged, "")
            repaired.append(rel)
            resolved.append(rel)
        else:
            merged = _CONFLICT.sub(lambda m: m.group(1), text)
            theirs = _CONFLICT.sub(lambda m: m.group(2), text)
            _atomic_write_text(path + ".theirs", theirs)
            parked.append(rel + ".theirs")
            resolved.append(rel)
        _atomic_write_text(path, merged, mode=file_mode)
    if memory_git.owns_repo(root) and resolved:
        _git(root, "add", "--", *resolved, check=False)
    return {"repaired": repaired, "parked": parked}


# --- signed handoff --------------------------------------------------------------------


def _key(root: str) -> bytes:
    env = _configuration_getenv("UNIMEM_HANDOFF_KEY", "").strip()
    if env:
        if len(env) < 32:
            raise MemfsError("UNIMEM_HANDOFF_KEY must be at least 32 characters")
        return env.encode()
    path = os.path.join(paths.memory_dir(root), KEY_FILE)
    try:
        with open(path, "rb") as fh:
            key = fh.read().strip()
    except FileNotFoundError:
        raise MemfsError("no handoff key: set UNIMEM_HANDOFF_KEY or run `unimem memory keygen`") from None
    if len(key) < 32:
        raise MemfsError(f"{path}: the key is too short")
    return key


def keygen(root: str, *, force: bool = False) -> str:
    path = os.path.join(paths.memory_dir(root), KEY_FILE)
    if os.path.exists(path) and not force:
        raise MemfsError(f"{path} exists; pass --force to replace it (outstanding handoffs stop verifying)")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # A fresh 0600 file swapped in atomically: a replaced key never inherits a
    # looser mode from the old file, and a symlink at *path* is replaced, not followed.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix="." + KEY_FILE + ".", suffix=".tmp")
    try:
        from unimem import windows_acl

        # Restrict the empty temporary file before secret bytes enter it; on
        # Windows the mode argument does not express a DACL.
        windows_acl.make_owner_only(tmp)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_urlsafe(48))
            fh.flush()
            os.fsync(fh.fileno())
        paths.replace_file(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return path


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _tree_digest(root: str, rev: str, paths_: list[str]) -> str:
    out = _git(root, "ls-tree", "-r", rev, "--", *paths_)
    return hashlib.sha256(out.encode()).hexdigest()


def handoff(
    root: str, *, audience: str, issuer: str = "", ttl_seconds: int = 3600, scope: list[str] | None = None
) -> str:
    """A token naming a committed memory state that `audience` may take over: the commit,
    a digest of the files in scope, who issued it and until when it holds."""
    require_repo(root)
    if not re.fullmatch(r"[A-Za-z0-9._:@-]{1,128}", audience or ""):
        raise MemfsError("audience must be 1-128 characters of letters, digits and . _ : @ -")
    pending = status(root)["changed"]
    if pending:
        raise MemfsError(f"{len(pending)} uncommitted change(s); commit memory before handing it off")
    scope = scope or ["memory"]
    commit_id = memory_git.head_hash(root)
    if not commit_id:
        raise MemfsError("memory has no commits yet; run `unimem memory commit` first")
    now = int(time.time())
    claims = {
        "v": 1,
        "commit": commit_id,
        "scope": scope,
        "tree": _tree_digest(root, commit_id, scope),
        "aud": audience,
        "iss": issuer or os.environ.get("USER", "unimem"),
        "iat": now,
        "exp": now + max(60, min(int(ttl_seconds), 30 * 86400)),
        "nonce": secrets.token_hex(8),
    }
    body = _b64(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_key(root), body.encode(), hashlib.sha256).digest())
    return f"cth1.{body}.{sig}"


def verify_handoff(root: str, token: str, *, audience: str | None = None) -> dict:
    """Check a handoff: signature, expiry, audience, that the commit exists here, and
    whether memory has moved on since (drift)."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "cth1":
        raise MemfsError("not a handoff token")
    expected = _b64(hmac.new(_key(root), parts[1].encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected.encode(), parts[2].encode("utf-8", "replace")):
        raise MemfsError("signature does not verify (wrong key, or the token was altered)")
    try:
        claims = json.loads(_unb64(parts[1]))
    except ValueError:
        raise MemfsError("malformed token body") from None
    import math

    exp = claims.get("exp", 0)
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp) or exp < time.time():
        raise MemfsError("the handoff has expired")
    if audience is not None and claims.get("aud") != audience:
        raise MemfsError(f"the handoff is for {claims.get('aud')!r}, not {audience!r}")
    commit = claims.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise MemfsError("malformed commit identifier in handoff token")
    require_repo(root)
    _git(root, "cat-file", "-e", f"{commit}^{{commit}}")
    if _tree_digest(root, claims["commit"], claims["scope"]) != claims["tree"]:
        raise MemfsError("the commit's files do not match what was handed off")
    head = memory_git.head_hash(root) or claims["commit"]
    drift = head != claims["commit"] and bool(
        _git(root, "diff", "--name-only", claims["commit"], head, "--", *claims["scope"]).strip()
    )
    return {**claims, "head": head, "drift": drift}


def sign_snapshot(root: str, *, issuer: str) -> dict:
    """Detached HMAC attestation of a committed memory tree, stored in git metadata."""
    from unimem import _jsonl, memory_authority

    require_repo(root)
    commit_id = memory_git.head_hash(root)
    if not commit_id or status(root)["changed"]:
        raise MemfsError("commit memory before signing its snapshot")
    claims = {
        "version": 1,
        "commit": commit_id,
        "tree": _tree_digest(root, commit_id, ["memory"]),
        "issuer": issuer,
        "scope": ["memory"],
    }
    if memory_authority.signing_config(root)["algorithm"] == "ed25519":
        row = {**claims, "origin": memory_authority.bind(root, claims)}
    else:
        signature = hmac.new(_key(root), json.dumps(claims, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        row = {**claims, "signature": signature}
    filename = _git(root, "rev-parse", "--git-path", "unimem-attestations").strip()
    if not os.path.isabs(filename):
        filename = os.path.join(root, filename)
    _jsonl.write_json(os.path.join(filename, commit_id + ".json"), row)
    return row


def verify_snapshot(root: str, attestation: dict) -> bool:
    import re

    from unimem import memory_authority

    try:
        claims = {k: v for k, v in attestation.items() if k not in ("signature", "origin")}
        if type(claims.get("version")) is not int or claims["version"] != 1:
            return False
        commit_id = claims.get("commit")
        if not isinstance(commit_id, str) or not re.fullmatch(r"[0-9a-f]{40,64}", commit_id):
            return False
        alg = memory_authority.signing_config(root).get("algorithm", "hmac-sha256")
        if alg == "ed25519":
            if "origin" not in attestation or "signature" in attestation:
                return False
            return (
                memory_authority.verify(root, attestation["origin"], claims)
                and _tree_digest(root, commit_id, claims["scope"]) == claims["tree"]
            )
        if "origin" in attestation or "signature" not in attestation:
            return False
        signature = hmac.new(_key(root), json.dumps(claims, sort_keys=True).encode(), hashlib.sha256).hexdigest()
        return (
            hmac.compare_digest(signature.encode(), str(attestation["signature"]).encode("utf-8", "replace"))
            and _tree_digest(root, commit_id, claims["scope"]) == claims["tree"]
        )
    except (KeyError, ValueError, TypeError, MemfsError):
        return False


def attach(root: str, shared_root: str, *, agent_id: str, token: str) -> dict:
    """Attach a read-only shared repository using an audience-bound handoff."""
    from unimem import _jsonl

    shared_root = os.path.realpath(shared_root)
    claims = verify_handoff(shared_root, token, audience=agent_id)
    if claims["drift"] or status(shared_root)["changed"] or claims["scope"] != ["memory"]:
        raise MemfsError("shared memory changed; create a fresh handoff")
    path = os.path.join(paths.memory_dir(root), "attachments.jsonl")
    row = {"shared_root": shared_root, "agent_id": agent_id, "handoff": token, "commit": claims["commit"]}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _jsonl.locked(path):
        if os.path.islink(path):
            raise MemfsError("attachments credential log must not be a symlink")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        from unimem import windows_acl

        # Validate/tighten the empty-or-existing credential log before this
        # handoff is appended. Unlike a silent repair on every read, an ACE for
        # an unexpected principal fails closed because the stored tokens may
        # already have been copied.
        windows_acl.ensure_private_credential(path)
        _jsonl.append_row(path, row, nofollow=True)
    return {k: v for k, v in row.items() if k != "handoff"}


def attached_roots(root: str, *, agent_id: str) -> list[str]:
    from unimem import _jsonl

    latest = {
        row["shared_root"]: row
        for row in _jsonl.read_rows(os.path.join(paths.memory_dir(root), "attachments.jsonl"))
        if row["agent_id"] == agent_id
    }
    result = []
    for shared_root, row in latest.items():
        claims = verify_handoff(shared_root, row["handoff"], audience=agent_id)
        if claims["drift"] or status(shared_root)["changed"] or claims["scope"] != ["memory"]:
            raise MemfsError("shared memory attachment drifted; refresh its handoff")
        result.append(shared_root)
    return result
