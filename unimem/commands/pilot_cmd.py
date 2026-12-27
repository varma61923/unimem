from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import sys

from unimem import (
    distill,
    evidence_io,
    experiment,
    impact,
    integrity,
    paths,
    pilot,
    reliability,
    taxonomy,
    trace_io,
)
from unimem.commands import experiment_cmd
from unimem.commands._shellout import run_script
from unimem.commands._validators import similarity_threshold as _similarity_threshold
from unimem.frontmatter import FrontmatterError


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "pilot",
        help="Run the pilot report, verify live webhook connectors (Zendesk/Intercom/GitHub), "
        "or generate a dated, signed live-outcome proof report covering Time, Cost, Risk, and CX.",
    )
    p.add_argument(
        "pilot_action",
        nargs="?",
        choices=("verify-connector", "report", "zendesk-ingest"),
        default=None,
        help="Optional live-pilot action: 'verify-connector', 'zendesk-ingest', or 'report'. "
        "Omit for legacy store report.",
    )
    p.add_argument("--agent-type", default=None)
    p.add_argument("--similarity-threshold", type=_similarity_threshold, default=0.3)
    p.add_argument("--min-cluster-size", type=int, default=2)
    p.add_argument("--min-evidence", type=int, default=reliability.DEFAULT_MIN_EVIDENCE)
    p.add_argument("--precision-floor", type=float, default=reliability.DEFAULT_PRECISION_FLOOR)
    p.add_argument("--cost-per-1k-tokens", type=float, default=None)
    p.add_argument("--value-per-error-avoided", type=float, default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--html", action="store_true", help="Write HTML to memory/benchmark_reports/")
    p.add_argument("--dest", default=None)
    # Live-pilot options (used with verify-connector / zendesk-ingest / report)
    p.add_argument("--connector", choices=("zendesk", "intercom", "github"), default=None)
    p.add_argument("--payload", default=None, help="Path to raw webhook JSON payload file.")
    p.add_argument("--headers", default=None, help="Path to JSON object of webhook HTTP headers.")
    p.add_argument("--secret", default=None, help="Webhook signing secret (prefer --secret-env).")
    p.add_argument("--secret-env", default=None, help="Environment variable holding webhook signing secret.")
    p.add_argument("--events", default=None, help="Path to JSONL file of Zendesk ticket event payloads.")
    p.add_argument("--window-days", type=float, default=7.0, help="Observation window (days) for reopen/escalation.")
    p.add_argument(
        "--escalation-tags",
        default=None,
        help="Comma-separated Zendesk tags treated as escalations (default: escalated,tier2,tier3).",
    )
    p.add_argument(
        "--escalate-on-urgent",
        action="store_true",
        help="Treat priority changes to URGENT inside the window as escalations.",
    )
    p.add_argument("--as-of", default=None, help="Optional ISO-8601 UTC cutoff timestamp for Zendesk replay.")
    p.add_argument("--workflow", default="live-workflow", help="Workflow name for the proof report.")
    p.add_argument("--source-mode", choices=("live", "simulated"), default="live")
    p.add_argument("--telemetry", default=None, help="Optional JSONL file of per-task Time/Cost/CX telemetry.")
    p.add_argument("--date-start", default=None)
    p.add_argument("--date-end", default=None)
    p.add_argument("--out-json", default=None, help="Write signed proof envelope JSON to path.")
    p.add_argument("--out-md", default=None, help="Write plain-English proof report Markdown to path.")
    p.add_argument("--signing-key", default=None, help="Optional Ed25519 private PEM file to sign the report.")
    p.set_defaults(func=run)


def _load_telemetry_jsonl(path: str | None) -> list[dict]:
    if not path:
        return []
    rows: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError as exc:
                raise ValueError(f"malformed telemetry JSONL at line {line_no}: {exc}") from None
            if not isinstance(item, dict):
                raise ValueError(f"telemetry JSONL line {line_no} must be a JSON object")
            rows.append(item)
    return rows


def _run_verify_connector(args: argparse.Namespace) -> int:
    from unimem import pilot_live

    if not args.connector or not args.payload or not args.headers:
        print("[unimem] verify-connector requires --connector, --payload, and --headers.", file=sys.stderr)
        return 2
    secret = args.secret or (os.environ.get(args.secret_env, "") if args.secret_env else "")
    if not secret:
        print("[unimem] provide webhook signing secret via --secret-env (preferred) or --secret.", file=sys.stderr)
        return 2
    if args.secret:
        print(
            "[unimem] warning: passing --secret on CLI exposes it to process listings; prefer --secret-env.",
            file=sys.stderr,
        )
    try:
        with open(args.payload, "rb") as fh:
            body = fh.read(pilot_live.MAX_WEBHOOK_BYTES + 1)
        with open(args.headers, encoding="utf-8") as fh:
            raw_headers = fh.read(65_537)
            if len(raw_headers) > 65_536:
                raise ValueError("headers file exceeds 64 KiB limit")
            headers = json.loads(raw_headers)
        result = pilot_live.verify_connector_event(args.connector, headers, body, secret)
    except (OSError, ValueError) as exc:
        print(f"[unimem] connector verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def _run_zendesk_ingest(args: argparse.Namespace) -> int:
    from unimem import pilot_live

    if not args.events:
        print("[unimem] zendesk-ingest requires --events PATH (JSONL of Zendesk event objects).", file=sys.stderr)
        return 2
    root = paths.resolve_root(args.dest)
    try:
        events = _load_telemetry_jsonl(args.events)
        tags = [t.strip() for t in args.escalation_tags.split(",") if t.strip()] if args.escalation_tags else None
        as_of = None
        if args.as_of:
            as_of = datetime.datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
        summary = pilot_live.replay_zendesk_events(
            root,
            events,
            window_days=args.window_days,
            escalation_tags=tags,
            escalate_on_urgent=bool(args.escalate_on_urgent),
            as_of=as_of,
        )
    except (OSError, ValueError) as exc:
        print(f"[unimem] zendesk-ingest failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2))
    return 0


def _run_live_report(args: argparse.Namespace) -> int:
    from unimem import pilot_live

    root = paths.resolve_root(args.dest)
    try:
        telemetry_rows = _load_telemetry_jsonl(args.telemetry)
        key_bytes = None
        if args.signing_key:
            with open(args.signing_key, "rb") as fh:
                key_bytes = fh.read(65_537)
                if len(key_bytes) > 65_536:
                    raise ValueError("signing key file exceeds 64 KiB limit")
        envelope = pilot_live.build_live_proof_report(
            root,
            workflow=args.workflow,
            source_mode=args.source_mode,
            telemetry_rows=telemetry_rows,
            date_start=args.date_start,
            date_end=args.date_end,
            signing_key_pem=key_bytes,
        )
    except ValueError as exc:
        print(f"[unimem] pilot report refused: {exc}", file=sys.stderr)
        return 2
    markdown = pilot_live.render_live_proof_markdown(envelope)
    if args.out_json:
        safe_json = paths.safe_prepare_output_path(args.out_json)
        with open(safe_json, "w", encoding="utf-8") as fh:
            json.dump(envelope, fh, indent=2)
            fh.write("\n")
    if args.out_md:
        safe_md = paths.safe_prepare_output_path(args.out_md)
        with open(safe_md, "w", encoding="utf-8") as fh:
            fh.write(markdown)
    if args.json:
        print(json.dumps(envelope, indent=2))
    else:
        print(markdown)
    return 0


def _load_pilot_metrics(root: str, agent_type: str | None) -> dict | None:
    extra = ["--json"]
    if agent_type:
        extra += ["--agent-type", agent_type]
    rc, out = run_script(
        root,
        "benchmark/pilot_metrics.py",
        extra,
        "pilot_metrics.py ships inside the unimem package, so this usually "
        "means a damaged install -- try `pip install --force-reinstall unimem`.",
        capture=True,
    )
    if rc != 0:
        return None
    try:
        data = json.loads(out)
        if isinstance(data, dict) and "error" in data:
            return None
        return data
    except json.JSONDecodeError:
        return None


def _load_traces(root: str) -> list[tuple[str, dict]]:
    tdir = paths.traces_dir(root)
    traces: list[tuple[str, dict]] = []
    for path in sorted(glob.glob(os.path.join(tdir, "*.md"))):
        if os.path.basename(path) == "README.md":
            continue
        try:
            instance, _ = trace_io.read(path)
        except FrontmatterError as exc:
            print(f"[unimem] warning: skipping unreadable trace {path}: {exc}", file=sys.stderr)
            continue
        traces.append((path, instance))
    return traces


def run(args: argparse.Namespace) -> int:
    action = getattr(args, "pilot_action", None)
    if action == "verify-connector":
        return _run_verify_connector(args)
    if action == "zendesk-ingest":
        return _run_zendesk_ingest(args)
    if action == "report":
        return _run_live_report(args)
    if args.json and args.html:
        print("[unimem] --json and --html are mutually exclusive.", file=sys.stderr)
        return 2

    root = paths.resolve_root(args.dest)

    raw_traces = _load_traces(root)
    all_instances = [inst for _, inst in raw_traces]
    matched_traces = [
        (path, inst) for path, inst in raw_traces if not args.agent_type or inst.get("agent_type") == args.agent_type
    ]
    trace_instances = [inst for _, inst in matched_traces]
    trace_candidates = [
        distill.TraceCandidate(
            id=inst["id"],
            path=path,
            title=inst.get("title", ""),
            context_text=inst.get("context_text", ""),
            solution_text=inst.get("solution_text", ""),
            tags=(
                [str(t) for t in inst.get("tags", []) if t is not None]
                if isinstance(inst.get("tags"), (list, tuple))
                else []
            ),
            agent_type=inst.get("agent_type", ""),
        )
        for path, inst in matched_traces
        if inst.get("id")
    ]
    lessons = evidence_io.load_active_lessons(root)
    tax = taxonomy.build_taxonomy(
        trace_candidates,
        lessons,
        similarity_threshold=args.similarity_threshold,
        min_cluster_size=args.min_cluster_size,
    )

    evidence = evidence_io.load_evidence(root, traces=all_instances)
    impact_report = impact.compute_impact(
        evidence,
        trace_instances,
        cost_per_1k_tokens=args.cost_per_1k_tokens,
        value_per_error_avoided=args.value_per_error_avoided,
    )

    scores = (
        reliability.score_lessons(
            evidence,
            min_evidence=args.min_evidence,
            precision_floor=args.precision_floor,
        )
        if evidence
        else []
    )
    harmful_lesson_slugs = [s.slug for s in scores if s.verdict == reliability.VERDICT_HARMFUL]

    all_rows, _rate, _corrupt = experiment_cmd._load(root)
    holdout_rows, _wanted_salt, _other = experiment_cmd.scope_to_current_salt(root, all_rows)
    obs = experiment_cmd._observations(holdout_rows)
    causal_report = integrity.audit(holdout_rows) if holdout_rows else None
    n_lines = causal_report.n_assignments if causal_report else 0
    causal_effects = (
        None
        if not holdout_rows
        else (
            experiment.analyze(obs, sequential=True)
            if (obs and causal_report is not None and causal_report.readable)
            else []
        )
    )

    pilot_json = _load_pilot_metrics(root, args.agent_type)
    if pilot_json:
        resolution_baseline = pilot_json["baseline"]["resolution_rate"]["value"]
        resolution_current = pilot_json["current"]["resolution_rate"]["value"]
        n_baseline_traces = pilot_json["baseline"]["n_traces"]
        n_current_traces = pilot_json["current"]["n_traces"]
    else:
        resolution_baseline = resolution_current = None
        n_baseline_traces = n_current_traces = 0

    resolution_delta = None
    if resolution_baseline is not None and resolution_current is not None:
        if resolution_baseline == 0:
            resolution_delta = 1.0 if resolution_current > 0 else 0.0
        else:
            resolution_delta = (resolution_current - resolution_baseline) / resolution_baseline

    report = pilot.PilotReport(
        taxonomy=tax,
        impact=impact_report,
        n_active_lessons=len(lessons),
        n_holdout_assignments=n_lines,
        causal_effects=causal_effects,
        resolution_baseline=resolution_baseline,
        resolution_current=resolution_current,
        resolution_delta=resolution_delta,
        n_baseline_traces=n_baseline_traces,
        n_current_traces=n_current_traces,
        harmful_lesson_slugs=harmful_lesson_slugs,
    )

    if args.json:
        import dataclasses

        print(
            json.dumps(
                {
                    "taxonomy": taxonomy.to_dict(report.taxonomy),
                    "impact": impact.to_dict(report.impact),
                    "n_active_lessons": report.n_active_lessons,
                    "n_holdout_assignments": report.n_holdout_assignments,
                    "causal_effects": (
                        None
                        if report.causal_effects is None
                        else [dataclasses.asdict(e) for e in report.causal_effects]
                    ),
                    "resolution_baseline": report.resolution_baseline,
                    "resolution_current": report.resolution_current,
                    "resolution_delta": report.resolution_delta,
                    "n_baseline_traces": report.n_baseline_traces,
                    "n_current_traces": report.n_current_traces,
                    "harmful_lesson_slugs": report.harmful_lesson_slugs,
                    "result": dataclasses.asdict(report.result),
                },
                indent=2,
            )
        )
        return 0

    if args.html:
        ts_display = datetime.datetime.now().isoformat(timespec="seconds")
        out_dir = os.path.join(paths.memory_dir(root), "benchmark_reports")
        os.makedirs(out_dir, exist_ok=True)
        ts_file = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        out_path = os.path.join(out_dir, f"pilot_report_{ts_file}.html")
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(pilot.render_html(report, ts_display))
        print(f"HTML report written: {out_path}")
        return 0

    print(pilot.render_markdown(report))
    return 0
