"""Single command to regenerate published LoCoMo retrieval and gateway latency figures.

Records exact UTC date, git commit SHA, dirty flag, hardware specs, dataset SHA-256,
and full runtime configuration. Supports `--check-env` for pre-flight verification.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def _hardware_info() -> dict[str, Any]:
    cpu_model = platform.processor() or "unknown"
    mem_gb: float | None = None
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                mem_gb = round(kb / (1024 * 1024), 2)
                break
    except (OSError, ValueError):
        pass
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_model": cpu_model,
        "logical_cores": os.cpu_count(),
        "ram_gb": mem_gb,
    }


def _git_info() -> dict[str, Any]:
    def _run(*cmd: str) -> str:
        try:
            proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, timeout=10, check=False)
            return proc.stdout.strip() if proc.returncode == 0 else "unknown"
        except (OSError, subprocess.SubprocessError):
            return "unknown"

    sha = _run("git", "rev-parse", "HEAD")
    dirty = bool(_run("git", "status", "--porcelain"))
    return {"commit": sha, "dirty": dirty}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _check_env(dataset_path: Path) -> dict[str, Any]:
    has_fastembed = importlib.util.find_spec("fastembed") is not None
    has_onnx = importlib.util.find_spec("onnxruntime") is not None
    dataset_exists = dataset_path.is_file()
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "git": _git_info(),
        "hardware": _hardware_info(),
        "dependencies": {"fastembed": has_fastembed, "onnxruntime": has_onnx},
        "dataset": {
            "path": str(dataset_path),
            "present": dataset_exists,
            "sha256": _sha256_file(dataset_path) if dataset_exists else None,
        },
        "ready_for_full_repro": has_fastembed and has_onnx and dataset_exists,
    }


def _run_step(cmd: list[str], cwd: Path) -> dict[str, Any]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    return {
        "command": " ".join(cmd),
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout[-4000:],
        "stderr_tail": proc.stderr[-2000:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="data/benchmarks/locomo10.json", help="Path to locomo10.json.")
    parser.add_argument("--out-dir", default="reports/repro_locomo", help="Directory for JSON + Markdown outputs.")
    parser.add_argument("--fetch", action="store_true", help="Fetch pinned datasets if missing.")
    parser.add_argument("--embedder", default="bge-small-en-v1.5")
    parser.add_argument("--baseline-budget", type=int, default=1500)
    parser.add_argument("--improved-budget", type=int, default=6000)
    parser.add_argument("--max-budget", type=int, default=16000)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--limit", type=int, default=None, help="Optional query cap for smoke runs.")
    parser.add_argument("--skip-gateway", action="store_true", help="Skip deployed_recall gateway latency step.")
    parser.add_argument("--check-env", action="store_true", help="Print hardware/dependency status and exit.")
    args = parser.parse_args(argv)

    dataset = (REPO_ROOT / args.data).resolve() if not os.path.isabs(args.data) else Path(args.data)
    if args.check_env:
        status = _check_env(dataset)
        print(json.dumps(status, indent=2))
        return 0 if status["ready_for_full_repro"] else 2

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.fetch and not dataset.is_file():
        subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "fetch_memory_benchmarks.py"),
                "--dest",
                str(dataset.parent),
                "--only",
                "locomo10.json",
            ],
            check=True,
        )

    env_info = _check_env(dataset)
    if not dataset.is_file():
        print(
            f"ERROR: dataset not found at {dataset}. Pass --fetch or run "
            "`python scripts/fetch_memory_benchmarks.py --dest data/benchmarks`.",
            file=sys.stderr,
        )
        return 2

    config = {
        "embedder": args.embedder,
        "baseline_budget": args.baseline_budget,
        "improved_budget": args.improved_budget,
        "max_budget": args.max_budget,
        "concurrency": args.concurrency,
        "limit": args.limit,
        "full_run": args.limit is None,
    }
    limit_args = ["--limit", str(args.limit)] if args.limit else []
    embedder_args = ["--embedder", args.embedder] if args.embedder else []
    steps: dict[str, Any] = {}
    steps["baseline_retrieval"] = _run_step(
        [
            sys.executable,
            str(REPO_ROOT / "benchmarks" / "conversation_bench.py"),
            "--dataset",
            "locomo",
            "--data",
            str(dataset),
            "--budget",
            str(args.baseline_budget),
            *embedder_args,
            "--out",
            str(out_dir / "locomo_baseline.json"),
            *limit_args,
        ],
        REPO_ROOT,
    )
    steps["improved_retrieval"] = _run_step(
        [
            sys.executable,
            str(REPO_ROOT / "benchmarks" / "conversation_bench.py"),
            "--dataset",
            "locomo",
            "--data",
            str(dataset),
            "--budget",
            str(args.improved_budget),
            "--adaptive-budget",
            "--max-budget",
            str(args.max_budget),
            *embedder_args,
            "--out",
            str(out_dir / "locomo_improved.json"),
            *limit_args,
        ],
        REPO_ROOT,
    )
    if not args.skip_gateway:
        steps["gateway_latency"] = _run_step(
            [
                sys.executable,
                str(REPO_ROOT / "benchmarks" / "deployed_recall.py"),
                "--data",
                str(dataset),
                "--concurrency",
                str(args.concurrency),
                "--out",
                str(out_dir / "gateway_latency.json"),
                *limit_args,
            ],
            REPO_ROOT,
        )

    ok = all(s["returncode"] == 0 for s in steps.values())
    report = {
        "schema": "unimem.locomo_repro.v1",
        "generated_at": env_info["generated_at"],
        "ok": ok,
        "config": config,
        "git": env_info["git"],
        "hardware": env_info["hardware"],
        "dataset": env_info["dataset"],
        "steps": steps,
    }
    (out_dir / "repro_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    hw = env_info["hardware"]
    md_lines = [
        "# LoCoMo & Gateway Latency Reproduction Report",
        "",
        f"- **Date (UTC):** {env_info['generated_at']}",
        f"- **Commit:** `{env_info['git']['commit']}` (dirty: `{env_info['git']['dirty']}`)",
        f"- **Dataset SHA-256:** `{env_info['dataset']['sha256']}`",
        f"- **Hardware:** {hw['cpu_model']} ({hw['logical_cores']} cores, {hw['ram_gb']} GB RAM, {hw['os']})",
        f"- **Python:** {hw['python']} · **Embedder:** `{args.embedder}` · **Full run:** `{config['full_run']}`",
        f"- **Budgets:** baseline `{args.baseline_budget}`, improved `{args.improved_budget}` "
        f"(adaptive up to `{args.max_budget}`) · **Concurrency:** `{args.concurrency}`",
        "",
        "| Step | Exit Code |",
        "|---|---:|",
    ]
    for name, step in steps.items():
        md_lines.append(f"| `{name}` | {step['returncode']} |")
    (out_dir / "repro_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print("\n".join(md_lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
