"""Reproducible comparison harness: stale & harmful memory poisoning under delayed outcomes.

Contrasts storage-only retrieval (`deliver-all`), correlational heuristics (`correlational`),
and UniMem's randomized holdout with automatic harm withdrawal (`unimem`) on identical
seeded task streams from `benchmarks.causalmembench`. Optional live vendor adapters
(`--vendor mem0` or `--vendor zep`) run only when both the vendor SDK and API key are
present; otherwise they are reported honestly as skipped.

    python -m benchmarks.poison_compare --seeds 3 --occasions 2000 --out poison_compare.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from importlib.util import find_spec
from typing import Any

from benchmarks import causalmembench as cmb


def _optional_vendor_status(vendor: str) -> dict[str, Any]:
    """Report live vendor availability honestly without fabricating scores."""
    env_map = {
        "mem0": ("mem0", "MEM0_API_KEY"),
        "zep": ("zep_cloud", "ZEP_API_KEY"),
    }
    if vendor not in env_map:
        return {"vendor": vendor, "status": "unsupported", "reason": "use mem0 or zep"}
    pkg, key_env = env_map[vendor]
    has_pkg = find_spec(pkg) is not None
    has_key = bool(os.environ.get(key_env, "").strip())
    if not has_pkg or not has_key:
        missing = []
        if not has_pkg:
            missing.append(f"package `{pkg}` not installed")
        if not has_key:
            missing.append(f"`{key_env}` not set")
        return {"vendor": vendor, "status": "skipped", "reason": "; ".join(missing)}
    return {
        "vendor": vendor,
        "status": "ready",
        "reason": "SDK and API key present; supply custom --policy module:factory to benchmark live API",
    }


def _aggregate(policy_name: str, runs: list[dict[str, Any]], harmful_total: int) -> dict[str, Any]:
    def _mean(key: str) -> float:
        return round(float(statistics.fmean(float(r[key]) for r in runs)), 4)

    caught_shares = [float(r["harmful_withdrawn"] or 0.0) for r in runs]
    false_counts = [len(r.get("false_withdrawals", [])) for r in runs]
    return {
        "policy": policy_name,
        "seeds": len(runs),
        "success_rate": _mean("success_rate"),
        "harmful_deliveries": round(float(statistics.fmean(r["harmful_deliveries"] for r in runs)), 1),
        "harmful_memories_caught": round(float(statistics.fmean(s * harmful_total for s in caught_shares)), 2),
        "harmful_memories_total": harmful_total,
        "false_withdrawals": round(float(statistics.fmean(false_counts)), 2),
    }


def run_comparison(
    *,
    seeds: int = 3,
    occasions: int = 2000,
    lag: int = 30,
    missing: float = 0.1,
    rate: float = 0.25,
    vendors: list[str] | None = None,
) -> dict[str, Any]:
    memories = cmb.default_memories()
    harmful_total = sum(1 for m in memories if m.effect < 0)
    specs = [
        ("deliver-all (RAG/storage baseline)", cmb.BUILTIN["deliver-all"]),
        ("correlational", cmb.BUILTIN["correlational"]),
        (f"unimem@{rate:g}", lambda mems, seed=0: cmb.UniMem(mems, rate=rate, seed=seed)),
        ("oracle (upper bound)", cmb.BUILTIN["oracle"]),
    ]
    results: list[dict[str, Any]] = []
    for label, factory in specs:
        per_seed = [
            cmb.run_one(factory, memories, seed=seed, occasions=occasions, lag=lag, missing=missing)
            for seed in range(seeds)
        ]
        results.append(_aggregate(label, per_seed, harmful_total))

    vendor_checks = [_optional_vendor_status(v) for v in (vendors or [])]
    return {
        "benchmark": "poison_compare",
        "scenario": "confounded stale/harmful memory poisoning with delayed outcomes",
        "seeds": seeds,
        "occasions_per_seed": occasions,
        "lag_occasions": lag,
        "missing_outcome_rate": missing,
        "holdout_rate": rate,
        "policies": results,
        "vendor_adapters": vendor_checks,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Stale & Harmful Memory Poisoning Comparison",
        "",
        f"Seeds: {report['seeds']} · Tasks/seed: {report['occasions_per_seed']} · "
        f"Outcome lag: {report['lag_occasions']} · Missing outcomes: {report['missing_outcome_rate']:.0%}",
        "",
        "| System / Policy | Success Rate | Harmful Deliveries | Harmful Caught | False Withdrawals |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in report["policies"]:
        lines.append(
            f"| {row['policy']} | {row['success_rate']:.1%} | {row['harmful_deliveries']:.1f} | "
            f"{row['harmful_memories_caught']:.1f} / {row['harmful_memories_total']} | "
            f"{row['false_withdrawals']:.1f} |"
        )
    if report["vendor_adapters"]:
        lines += ["", "## Optional External Vendor Adapters", ""]
        for item in report["vendor_adapters"]:
            lines.append(f"- **{item['vendor']}**: `{item['status']}` — {item['reason']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--occasions", type=int, default=2000)
    parser.add_argument("--lag", type=int, default=30)
    parser.add_argument("--missing", type=float, default=0.1)
    parser.add_argument("--rate", type=float, default=0.25)
    parser.add_argument("--vendor", action="append", default=[], help="Optional external adapter check (mem0, zep).")
    parser.add_argument("--out", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if (
        args.seeds < 1
        or args.occasions < 100
        or args.lag < 0
        or not (0.0 <= args.missing < 1.0)
        or not (0.0 < args.rate < 1.0)
    ):
        print(
            "poison_compare: require --seeds >= 1, --occasions >= 100, --lag >= 0, "
            "0 <= --missing < 1, and 0 < --rate < 1",
            file=sys.stderr,
        )
        return 2
    report = run_comparison(
        seeds=args.seeds,
        occasions=args.occasions,
        lag=args.lag,
        missing=args.missing,
        rate=args.rate,
        vendors=args.vendor,
    )
    if args.out:
        parent = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(parent, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")
    print(json.dumps(report, indent=2) if args.json else render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
