from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from typing import Literal, overload

from unimem import warm
from unimem.configuration import getenv as _configuration_getenv


def has_attention_deps() -> bool:
    return (
        importlib.util.find_spec("numpy") is not None and importlib.util.find_spec("sentence_transformers") is not None
    )


def packaged_reference_dir() -> str:
    """Where reference scripts that ship inside the wheel live."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reference")


def _store_scripts_allowed() -> bool:
    return _configuration_getenv("UNIMEM_ALLOW_STORE_SCRIPTS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def find_reference_script(root: str, relative: str) -> str | None:
    """Locate a reference-implementation script (attention/query.py, benchmark/...)."""
    if _store_scripts_allowed():
        root_real = os.path.realpath(root)
        raw_path = os.path.join(root_real, relative)
        if os.path.islink(raw_path):
            return None
        store_copy = os.path.realpath(raw_path)
        try:
            inside = os.path.commonpath((root_real, store_copy)) == root_real
        except ValueError:
            inside = False
        if not inside or not os.path.isfile(store_copy):
            return None
        current = os.path.abspath(os.path.join(root, relative))
        root_abs = os.path.abspath(root)
        while current.startswith(root_abs) and current != root_abs:
            if os.path.islink(current):
                return None
            current = os.path.dirname(current)
        print(
            "[unimem] warning: running reference script from store root "
            f"{store_copy} (UNIMEM_ALLOW_STORE_SCRIPTS=1); packaged copy "
            "ignored. Only set this for a repo checkout you trust.",
            file=sys.stderr,
        )
        return store_copy
    packaged_copy = os.path.join(packaged_reference_dir(), os.path.basename(relative))
    if os.path.isfile(packaged_copy):
        return packaged_copy
    return None


@overload
def run_script(
    root: str,
    relative: str,
    extra_args: list[str],
    missing_hint: str,
    capture: Literal[False] = False,
    extra_env: dict[str, str] | None = None,
) -> int: ...


@overload
def run_script(
    root: str,
    relative: str,
    extra_args: list[str],
    missing_hint: str,
    capture: Literal[True],
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str]: ...


def run_script(
    root: str,
    relative: str,
    extra_args: list[str],
    missing_hint: str,
    capture: bool = False,
    extra_env: dict[str, str] | None = None,
) -> int | tuple[int, str]:
    """Run a reference script as a subprocess."""
    script = find_reference_script(root, relative)
    if script is None:
        print(
            f"[unimem] Could not find {relative}. {missing_hint}",
            file=sys.stderr,
        )
        return (1, "") if capture else 1
    env = dict(os.environ)
    env["UNIMEM_ROOT"] = root
    env["PYTHONUTF8"] = "1"
    env["PYTHONSAFEPATH"] = "1"
    if "PYTHONPATH" in env:
        cleaned = [p for p in env["PYTHONPATH"].split(os.pathsep) if p and os.path.isabs(p)]
        if cleaned:
            env["PYTHONPATH"] = os.pathsep.join(cleaned)
        else:
            env.pop("PYTHONPATH", None)
    if extra_env:
        env.update(extra_env)

    if not extra_env and warm.enabled(relative):
        answered = warm.run(
            warm.worker_script(relative, script),
            extra_args,
            root,
            env,
            build=warm.worker_script(relative, script) != script,
        )
        if answered is not None:
            rc, out, err = answered
            if err:
                sys.stderr.write(err)
                sys.stderr.flush()
            if capture:
                return rc, out
            sys.stdout.write(out)
            sys.stdout.flush()
            return rc

    import inspect

    cmd = [sys.executable]
    if sys.version_info >= (3, 11):
        cmd.append("-P")
    cmd.extend([script, *extra_args])

    raw_timeout = os.environ.get("UNIMEM_SCRIPT_TIMEOUT_SECONDS", "").strip()
    try:
        timeout_seconds = max(1.0, min(600.0, float(raw_timeout))) if raw_timeout else 120.0
    except ValueError:
        timeout_seconds = 120.0
    sig = inspect.signature(subprocess.run)
    run_kwargs: dict = {}
    if "timeout" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        run_kwargs["timeout"] = timeout_seconds

    try:
        if capture:
            result = subprocess.run(
                cmd,
                env=env,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **run_kwargs,
            )
            return result.returncode, result.stdout
        completed = subprocess.run(cmd, env=env, **run_kwargs)
        return completed.returncode
    except subprocess.TimeoutExpired:
        msg = f"[unimem] reference script {relative} timed out after {timeout_seconds:.0f}s\n"
        if capture:
            return 124, msg
        sys.stderr.write(msg)
        sys.stderr.flush()
        return 124
