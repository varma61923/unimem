"""Run UniMem's real holdout loop on coding tasks in this repo using CI pass/fail.

Strictly honest:
- Historical GitHub Actions runs are recorded ONLY as non-randomized baseline context
  (never backfilled as fake treatment/control exposures).
- Randomized holdout assignments and CI pass/fail outcomes use `unimem.holdout_io`,
  `unimem.integrity`, and `unimem.pilot_live`.
- Reports `not enough data` per memory whenever exposures or control observations
  are missing or statistically underpowered.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from unimem import evidence_io, holdout_io, paths, pilot_live  # noqa: E402


def _fetch_recent_ci_runs(limit: int = 20) -> list[dict[str, Any]]:
    """Fetch recent real GitHub Actions run conclusions as baseline context."""
    try:
        proc = subprocess.run(
            [
                "gh",
                "run",
                "list",
                "--limit",
                str(max(1, min(limit, 100))),
                "--json",
                "databaseId,workflowName,headSha,headBranch,conclusion,status,createdAt,event",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout)
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def _ci_baseline_summary(runs: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [r for r in runs if isinstance(r, dict) and r.get("status") == "completed"]
    passed = sum(1 for r in completed if r.get("conclusion") == "success")
    failed = sum(1 for r in completed if r.get("conclusion") in ("failure", "timed_out", "cancelled"))
    return {
        "source": "gh run list (non-randomized baseline context only)",
        "runs_fetched": len(runs),
        "completed": len(completed),
        "passed": passed,
        "failed_or_cancelled": failed,
        "sample_shas": sorted({str(r.get("headSha", ""))[:8] for r in completed if r.get("headSha")})[:10],
    }


def _ensure_store(root: Path, rate: float) -> holdout_io.ExperimentConfig:
    if not (root / "memory").is_dir():
        (root / "memory").mkdir(parents=True, exist_ok=True)
    for sub in ("traces", "lessons"):
        (root / "memory" / sub).mkdir(parents=True, exist_ok=True)
    cfg = holdout_io.load_config(str(root))
    if not cfg.started_at:
        cfg = holdout_io.configure(str(root), rate=rate)
    return cfg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, help="UniMem store root for this coding holdout.")
    parser.add_argument("--workflow", default="unimem-repo-ci", help="Workflow name in the report.")
    parser.add_argument("--rate", type=float, default=0.5, help="Holdout withholding rate (0 < rate < 1).")
    parser.add_argument("--ci-limit", type=int, default=20, help="Number of recent gh CI runs for baseline context.")
    parser.add_argument("--record-occasion", default=None, help="Record a real coding task occasion ID.")
    parser.add_argument(
        "--candidates",
        default="",
        help="Comma-separated active lesson slugs eligible for --record-occasion.",
    )
    parser.add_argument(
        "--ci-conclusion",
        choices=("success", "failure"),
        default=None,
        help="Actual CI pass/fail outcome for --record-occasion.",
    )
    parser.add_argument("--out-json", required=True, help="Path to write dated JSON report.")
    parser.add_argument("--out-md", required=True, help="Path to write dated Markdown report.")
    parser.add_argument("--no-gh", action="store_true", help="Skip fetching baseline CI runs via gh.")
    args = parser.parse_args(argv)

    if not (0.0 < args.rate < 1.0):
        parser.error("--rate must be strictly between 0 and 1")
    root = Path(args.dest).resolve()
    cfg = _ensure_store(root, args.rate)

    if args.record_occasion:
        slugs = [s.strip() for s in args.candidates.split(",") if s.strip()]
        if slugs:
            holdout_io.assign_and_log(
                str(root),
                slugs,
                occasion_id=args.record_occasion,
                rate=cfg.rate or args.rate,
                salt=cfg.salt,
            )
        if args.ci_conclusion is not None:
            holdout_io.record_outcome(str(root), args.record_occasion, args.ci_conclusion == "success")

    active_lessons = [
        str(getattr(les, "slug", "") or (les.get("slug", "") if isinstance(les, dict) else ""))
        for les in evidence_io.load_active_lessons(str(root))
    ]
    active_lessons = [s for s in active_lessons if s]
    if not active_lessons:
        ldir = Path(paths.lessons_dir(str(root)))
        if ldir.is_dir():
            active_lessons = sorted(
                p.stem.removeprefix("lesson_") for p in ldir.glob("lesson_*.md") if p.name != "lesson_template.md"
            )

    envelope = pilot_live.build_live_proof_report(
        str(root),
        workflow=args.workflow,
        source_mode="live",
    )
    baseline = _ci_baseline_summary([] if args.no_gh else _fetch_recent_ci_runs(args.ci_limit))
    envelope["report"]["ci_baseline_context"] = baseline
    envelope["report"]["tracked_lessons_without_observations"] = [
        slug
        for slug in active_lessons
        if slug not in {row["lesson_slug"] for row in envelope["report"].get("per_memory_results", [])}
    ]
    envelope["report"]["generated_date"] = datetime.datetime.now(datetime.timezone.utc).date().isoformat()

    md = pilot_live.render_live_proof_markdown(envelope)
    extra_lines = [
        "",
        "## Repository CI Baseline Context (Non-Randomized)",
        "",
        f"- **Completed runs inspected:** {baseline['completed']} "
        f"({baseline['passed']} passed, {baseline['failed_or_cancelled']} failed/cancelled)",
        "- Historical CI runs were **not** randomized by UniMem at commit time, so they are "
        "reported as baseline context only and never counted as treatment or control exposures.",
    ]
    if envelope["report"]["tracked_lessons_without_observations"]:
        extra_lines += [
            "",
            "## Tracked Lessons With Zero Resolved Holdout Observations",
            "",
            "| Lesson | Exposures | Control | Effect | 95% CI | Verdict |",
            "|---|---:|---:|---:|---|---|",
        ]
        for slug in envelope["report"]["tracked_lessons_without_observations"]:
            extra_lines.append(f"| `{slug}` | 0 | 0 | N/A | N/A | not enough data |")
    md = md + "\n".join(extra_lines) + "\n"

    for target, content in ((args.out_json, json.dumps(envelope, indent=2) + "\n"), (args.out_md, md)):
        parent = os.path.dirname(os.path.abspath(target))
        os.makedirs(parent, exist_ok=True)
        Path(target).write_text(content, encoding="utf-8")

    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
