"""Turnkey live-workflow pilot verification and signed business-impact reporting.

Evaluates real webhook events from Zendesk, Intercom, or GitHub through UniMem's
randomized holdout loop, separates ``source_mode: "live"`` from ``"simulated"``,
computes the 4 enterprise KPIs (Time, Cost, Risk, CX) strictly from logged task
telemetry, and signs the aggregate proof envelope using the Ed25519 format in
``benchmarks/signed_results.py`` (or SHA-256 receipt when no signing key is given).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import statistics
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from unimem import experiment, holdout_io, integrity
from unimem.commands import experiment_cmd

SUPPORTED_CONNECTORS = ("zendesk", "intercom", "github")
VALID_SOURCE_MODES = ("live", "simulated")
PUBLIC_RESULTS_FORMAT = "unimem-public-results-v1"
PUBLIC_RESULTS_DOMAIN = b"UniMem public benchmark report v1\x00"
MAX_WEBHOOK_BYTES = 1_048_576  # 1 MiB DoS cap
MAX_REPORT_BYTES = 8 * 1024 * 1024  # 8 MiB, matches benchmarks/signed_results.py
ZENDESK_TOLERANCE_SECONDS = 300
INTERCOM_FRESHNESS_SECONDS = 3 * 3600
INTERCOM_SKEW_SECONDS = 300


def _header(headers: Mapping[str, Any], name: str) -> str:
    lowered = name.lower()
    for key, value in headers.items():
        if str(key).lower() == lowered:
            return str(value)
    return ""


def _parse_iso(stamp: str | None) -> datetime:
    if not stamp:
        raise ValueError("missing webhook timestamp")
    text = stamp.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _finite_float(value: object, *, non_negative: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    num = float(value)
    if not math.isfinite(num):
        return None
    if non_negative and num < 0:
        return None
    return num


def _is_simulated_demo_store(root: str) -> bool:
    """Detect stores produced by `unimem demo` or synthetic pack demos."""
    try:
        from unimem import functions

        if functions.is_demo_store(root):
            return True
    except Exception:  # noqa: BLE001 - optional metadata check must not hide real stores
        pass
    try:
        cfg = holdout_io.load_config(root)
    except Exception:  # noqa: BLE001
        return False
    note = str(getattr(cfg, "note", "") or "").strip().lower()
    salt = str(getattr(cfg, "salt", "") or "").strip().lower()
    return note.startswith("unimem demo") or salt.startswith("demo-")


def verify_connector_event(
    connector: str,
    headers: Mapping[str, Any],
    body: bytes,
    secret: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify webhook signature, freshness window, and extract normalized outcome signals.

    Mirrors the HMAC and replay-window contracts in ``hub/connectors/`` using stdlib
    only so the local CLI keeps its minimal dependency footprint (PyYAML only).
    """
    provider = connector.strip().lower()
    if provider not in SUPPORTED_CONNECTORS:
        raise ValueError(f"unsupported connector {connector!r}; choose one of {', '.join(SUPPORTED_CONNECTORS)}")
    if not isinstance(headers, Mapping):
        raise ValueError("webhook headers must be a mapping")
    if not isinstance(body, (bytes, bytearray)):
        raise ValueError("webhook body must be bytes")
    if len(body) > MAX_WEBHOOK_BYTES:
        raise ValueError(f"webhook body exceeds {MAX_WEBHOOK_BYTES} byte limit")
    if not secret:
        raise ValueError("signing secret is required to verify connector payloads")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    raw_bytes = bytes(body)
    if provider == "zendesk":
        sig = _header(headers, "x-zendesk-webhook-signature")
        stamp = _header(headers, "x-zendesk-webhook-signature-timestamp")
        if not sig or not stamp:
            raise ValueError("missing Zendesk signature headers")
        expected = base64.b64encode(
            hmac.new(secret.encode("utf-8"), stamp.encode("utf-8") + raw_bytes, hashlib.sha256).digest()
        ).decode("ascii")
        if not hmac.compare_digest(expected.encode("utf-8"), sig.encode("utf-8")):
            raise ValueError("Zendesk signature does not match")
        signed_at = _parse_iso(stamp)
        if abs((current - signed_at).total_seconds()) > ZENDESK_TOLERANCE_SECONDS:
            raise ValueError("Zendesk signature timestamp outside replay window")
    elif provider == "intercom":
        supplied = _header(headers, "x-hub-signature")
        if not supplied.startswith("sha1="):
            raise ValueError("missing or malformed X-Hub-Signature")
        expected = "sha1=" + hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha1).hexdigest()  # noqa: S324
        if not hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8")):
            raise ValueError("Intercom signature does not match")
    elif provider == "github":
        supplied = _header(headers, "x-hub-signature-256")
        if not supplied.startswith("sha256="):
            raise ValueError("missing or malformed X-Hub-Signature-256")
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8")):
            raise ValueError("GitHub signature does not match")
        if not _header(headers, "x-github-delivery").strip():
            raise ValueError("missing X-GitHub-Delivery header")

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"connector payload is not valid UTF-8 JSON: {exc}") from None
    if not isinstance(payload, dict):
        raise ValueError("connector payload must be a JSON object")

    if provider == "intercom":
        created = payload.get("created_at")
        if isinstance(created, bool) or not isinstance(created, (int, float)) or not math.isfinite(float(created)):
            raise ValueError("Intercom notification is missing numeric created_at")
        age = current.timestamp() - float(created)
        if age > INTERCOM_FRESHNESS_SECONDS or age < -INTERCOM_SKEW_SECONDS:
            raise ValueError("Intercom notification outside the freshness window")
        if not str(payload.get("id") or "").strip():
            raise ValueError("Intercom notification is missing id")

    signals: list[dict[str, Any]] = []
    if provider == "zendesk":
        kind = payload.get("type")
        detail, event = payload.get("detail") or {}, payload.get("event") or {}
        ticket_id = str(detail.get("id") or "") if isinstance(detail, dict) else ""
        if kind == "zen:event-type:ticket.status_changed" and ticket_id and isinstance(event, dict):
            cur = str(event.get("current") or "").upper()
            prev = str(event.get("previous") or "").upper()
            if cur in {"SOLVED", "CLOSED"} and prev not in {"SOLVED", "CLOSED"}:
                signals.append({"kind": "success", "occasion_id": ticket_id, "note": f"{prev or '?'} -> {cur}"})
            elif prev in {"SOLVED", "CLOSED"} and cur and cur not in {"SOLVED", "CLOSED"}:
                signals.append({"kind": "reversal", "occasion_id": ticket_id, "note": f"reopened {prev} -> {cur}"})
        elif kind == "zen:event-type:ticket.csat_received" and ticket_id and isinstance(event, dict):
            sat = event.get("satisfaction_score")
            score = str((sat.get("score") if isinstance(sat, dict) else "") or "").upper()
            if score == "BAD":
                signals.append({"kind": "failure", "occasion_id": ticket_id, "note": "CSAT BAD"})
    elif provider == "intercom":
        topic = payload.get("topic")
        data = payload.get("data")
        item = (data.get("item") if isinstance(data, dict) else None) or {}
        conv_id = str(item.get("id") or "") if isinstance(item, dict) else ""
        if conv_id and topic == "conversation.admin.closed":
            signals.append({"kind": "success", "occasion_id": conv_id, "note": "closed"})
        elif conv_id and topic in {"conversation.admin.opened", "conversation.user.replied"}:
            signals.append({"kind": "reversal", "occasion_id": conv_id, "note": str(topic).rsplit(".", 1)[-1]})
    elif provider == "github":
        ev = _header(headers, "x-github-event")
        if ev == "pull_request" and payload.get("action") == "closed":
            pr = payload.get("pull_request")
            if not isinstance(pr, dict):
                raise ValueError("pull_request must be a JSON object")
            num = str(payload.get("number", pr.get("number", "")))
            if num:
                won = pr.get("merged") is True
                signals.append(
                    {
                        "kind": "success" if won else "failure",
                        "occasion_id": num,
                        "note": "merged" if won else "closed without merging",
                    }
                )
        elif ev == "check_run" and payload.get("action") == "completed":
            cr = payload.get("check_run")
            if not isinstance(cr, dict):
                raise ValueError("check_run must be a JSON object")
            conclusion = str(cr.get("conclusion") or "").lower()
            occasion_id = str(cr.get("head_sha") or cr.get("id") or "")
            if occasion_id and conclusion in {"success", "failure", "timed_out"}:
                signals.append(
                    {
                        "kind": "success" if conclusion == "success" else "failure",
                        "occasion_id": occasion_id,
                        "note": f"ci:{conclusion}",
                    }
                )

    return {
        "verified": True,
        "connector": provider,
        "delivery_verified_at": current.isoformat(),
        "signal_count": len(signals),
        "signals": signals,
    }


def _median(values: list[float]) -> float | None:
    return round(float(statistics.median(values)), 3) if values else None


def _mean(values: list[float]) -> float | None:
    return round(float(statistics.fmean(values)), 4) if values else None


def compute_business_kpis(
    telemetry_rows: list[dict[str, Any]],
    withdrawn_lessons: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute Time, Cost, Risk, and CX KPIs strictly from finite logged task telemetry.

    Missing, non-finite, or negative operational telemetry fields are ignored and reported
    as ``None`` (never estimated or fabricated).
    """
    latencies = [
        v for r in telemetry_rows if (v := _finite_float(r.get("recall_latency_ms"), non_negative=True)) is not None
    ]
    res_treated = [
        v
        for r in telemetry_rows
        if r.get("arm") == "treatment"
        and (v := _finite_float(r.get("resolution_seconds"), non_negative=True)) is not None
    ]
    res_control = [
        v
        for r in telemetry_rows
        if r.get("arm") == "control"
        and (v := _finite_float(r.get("resolution_seconds"), non_negative=True)) is not None
    ]
    res_delta_pct: float | None = None
    if res_treated and res_control:
        c_mean = statistics.fmean(res_control)
        if c_mean > 0:
            t_mean = statistics.fmean(res_treated)
            res_delta_pct = round(((t_mean - c_mean) / c_mean) * 100.0, 2)

    tokens = [v for r in telemetry_rows if (v := _finite_float(r.get("token_overhead"), non_negative=True)) is not None]
    cost_treated = [
        v
        for r in telemetry_rows
        if r.get("arm") == "treatment" and (v := _finite_float(r.get("cost_usd"), non_negative=True)) is not None
    ]
    cost_control = [
        v
        for r in telemetry_rows
        if r.get("arm") == "control" and (v := _finite_float(r.get("cost_usd"), non_negative=True)) is not None
    ]
    cost_delta_usd = (
        round(statistics.fmean(cost_treated) - statistics.fmean(cost_control), 4)
        if cost_treated and cost_control
        else None
    )

    cx_treated = [
        1.0 if r.get("reopened_or_escalated") else 0.0
        for r in telemetry_rows
        if r.get("arm") == "treatment" and isinstance(r.get("reopened_or_escalated"), bool)
    ]
    cx_control = [
        1.0 if r.get("reopened_or_escalated") else 0.0
        for r in telemetry_rows
        if r.get("arm") == "control" and isinstance(r.get("reopened_or_escalated"), bool)
    ]
    cx_delta_pts = (
        round((statistics.fmean(cx_treated) - statistics.fmean(cx_control)) * 100.0, 2)
        if cx_treated and cx_control
        else None
    )

    return {
        "time": {
            "median_recall_latency_ms": _median(latencies),
            "resolution_time_treatment_s": _mean(res_treated),
            "resolution_time_control_s": _mean(res_control),
            "resolution_time_delta_pct": res_delta_pct,
        },
        "cost": {
            "avg_token_overhead": _mean(tokens),
            "cost_per_task_treatment_usd": _mean(cost_treated),
            "cost_per_task_control_usd": _mean(cost_control),
            "cost_per_task_delta_usd": cost_delta_usd,
        },
        "risk": {
            "harmful_rules_withdrawn": len(withdrawn_lessons),
            "audit_receipt_ids": [str(item["audit_receipt_id"]) for item in withdrawn_lessons],
        },
        "cx": {
            "reopen_or_escalation_treatment_rate": _mean(cx_treated),
            "reopen_or_escalation_control_rate": _mean(cx_control),
            "reopen_or_escalation_delta_pts": cx_delta_pts,
        },
    }


def _receipt_id(
    lesson_slug: str,
    source_mode: str,
    date_window: dict[str, str],
    verdict: str,
    lift_pct: float | None,
    n_injected: int,
    n_withheld: int,
) -> str:
    seed = (
        f"{lesson_slug}|{source_mode}|{date_window.get('start', '')}|{date_window.get('end', '')}"
        f"|{verdict}|{lift_pct}|{n_injected}|{n_withheld}"
    )
    return "rcpt-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _serialize_effect(eff: Any, *, source_mode: str, date_window: dict[str, str]) -> dict[str, Any]:
    ci_low = _finite_float(getattr(eff, "ci_low", None))
    ci_high = _finite_float(getattr(eff, "ci_high", None))
    if (ci_low is None or ci_high is None) and hasattr(eff, "ci_95"):
        ci = getattr(eff, "ci_95")
        if isinstance(ci, (list, tuple)) and len(ci) == 2:
            ci_low, ci_high = _finite_float(ci[0]), _finite_float(ci[1])
    e_val = _finite_float(getattr(eff, "e_value", None), non_negative=True)
    p_val = _finite_float(getattr(eff, "p_value", None), non_negative=True)
    if p_val is None and e_val is not None and e_val > 0:
        p_val = min(1.0, 1.0 / e_val)
    raw_effect = _finite_float(getattr(eff, "effect", None))
    lift_pct = round(raw_effect * 100.0, 2) if raw_effect is not None else None
    n_injected = int(getattr(eff, "n_injected", 0) or 0)
    n_withheld = int(getattr(eff, "n_withheld", 0) or 0)
    slug = str(getattr(eff, "lesson_slug", ""))
    verdict = str(getattr(eff, "verdict", ""))
    return {
        "lesson_slug": slug,
        "verdict": verdict,
        "lift_pct": lift_pct,
        "ci_95_pct": [round(ci_low * 100.0, 2), round(ci_high * 100.0, 2)]
        if ci_low is not None and ci_high is not None
        else None,
        "p_value": round(p_val, 6) if p_val is not None else None,
        "e_value": round(e_val, 4) if e_val is not None else None,
        "n_injected": n_injected,
        "n_withheld": n_withheld,
        "audit_receipt_id": _receipt_id(slug, source_mode, date_window, verdict, lift_pct, n_injected, n_withheld),
    }


def _sign_envelope(report: dict[str, Any], signing_key_pem: bytes | None = None) -> dict[str, Any]:
    """Attach canonical digest and optional Ed25519 signature compatible with signed_results.py."""
    raw = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("proof report exceeds 8 MiB signing limit")
    digest = hashlib.sha256(PUBLIC_RESULTS_DOMAIN + raw).hexdigest()
    envelope: dict[str, Any] = {
        "format": PUBLIC_RESULTS_FORMAT,
        "report": report,
        "sha256": digest,
    }
    if signing_key_pem is not None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_private_key

        key = load_pem_private_key(signing_key_pem, password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("signing key must be an Ed25519 private key in PEM format")
        envelope["public_key"] = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        envelope["signature"] = base64.b64encode(key.sign(PUBLIC_RESULTS_DOMAIN + raw)).decode("ascii")
    return envelope


def build_live_proof_report(
    root: str,
    *,
    workflow: str,
    source_mode: str = "live",
    telemetry_rows: list[dict[str, Any]] | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    signing_key_pem: bytes | None = None,
) -> dict[str, Any]:
    """Build a dated, signed live-outcome proof report from a UniMem store."""
    mode = source_mode.strip().lower()
    if mode not in VALID_SOURCE_MODES:
        raise ValueError(f"source_mode must be 'live' or 'simulated', got {source_mode!r}")
    if mode == "live" and _is_simulated_demo_store(root):
        raise ValueError(
            "refusing to generate a source_mode='live' report from a simulated demo store; pass --source-mode simulated"
        )

    all_rows, _rate, _corrupt = experiment_cmd._load(root)
    holdout_rows, _salt, _other = experiment_cmd.scope_to_current_salt(root, all_rows)
    obs = experiment_cmd._observations(holdout_rows)
    audit_report = integrity.audit(holdout_rows) if holdout_rows else None
    effects = (
        experiment.analyze(obs, sequential=True) if (obs and audit_report is not None and audit_report.readable) else []
    )

    def _field(row: Any, key: str) -> Any:
        return row.get(key) if isinstance(row, dict) else getattr(row, key, None)

    timestamps: list[str] = []
    for r in holdout_rows:
        ts = _field(r, "at") or _field(r, "resolved_at") or _field(r, "timestamp") or _field(r, "recorded_at")
        if isinstance(ts, datetime):
            timestamps.append(ts.isoformat())
        elif ts:
            timestamps.append(str(ts))
    today = datetime.now(timezone.utc).date().isoformat()
    window = {
        "start": date_start or (min(timestamps)[:10] if timestamps else today),
        "end": date_end or (max(timestamps)[:10] if timestamps else today),
    }

    per_memory: list[dict[str, Any]] = []
    promoted: list[dict[str, Any]] = []
    withdrawn: list[dict[str, Any]] = []
    for eff in effects:
        entry = _serialize_effect(eff, source_mode=mode, date_window=window)
        verdict = entry["verdict"].upper()
        if entry["n_injected"] < 1 or entry["n_withheld"] < 1 or verdict in ("UNDERPOWERED", "NO_DATA"):
            entry["plain_verdict"] = "not enough data"
        elif verdict == "HELPS":
            entry["plain_verdict"] = "HELPS"
            promoted.append(entry)
        elif verdict == "HURTS":
            entry["plain_verdict"] = "HURTS"
            withdrawn.append(entry)
        else:
            entry["plain_verdict"] = "NO_MEASURABLE_EFFECT"
        per_memory.append(entry)

    raw_findings = getattr(audit_report, "findings", None) or []
    warnings = (
        [
            f"{getattr(f, 'severity', 'INFO')} ({getattr(f, 'check', 'audit')}): {getattr(f, 'headline', f)}"
            if hasattr(f, "headline")
            else str(f)
            for f in raw_findings
        ]
        if audit_report is not None
        else ["no holdout rows — not enough data"]
    )
    verdict_str = str(getattr(audit_report, "verdict", "NO_DATA")) if audit_report is not None else "NO_DATA"
    total_tasks = len({str(_field(r, "occasion_id")) for r in holdout_rows if _field(r, "occasion_id")})

    meta = holdout_io.load_config(root) if hasattr(holdout_io, "load_config") else None
    holdout_rate = meta.get("rate") if isinstance(meta, dict) else getattr(meta, "rate", None)
    kpis = compute_business_kpis(list(telemetry_rows or []), withdrawn)

    report: dict[str, Any] = {
        "public_aggregate_only": True,
        "report_type": "unimem_live_pilot_proof",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workflow": workflow,
        "source_mode": mode,
        "date_window": window,
        "total_tasks_evaluated": total_tasks,
        "integrity_audit": {
            "verdict": verdict_str,
            "readable": bool(getattr(audit_report, "readable", False)) if audit_report is not None else False,
            "warnings": warnings,
        },
        "per_memory_results": per_memory,
        "promoted_lessons": promoted,
        "withdrawn_lessons": withdrawn,
        "business_kpis": kpis,
        "holdout_rate": holdout_rate,
    }
    return _sign_envelope(report, signing_key_pem=signing_key_pem)


def _fmt_p_e(p_val: float | None, e_val: float | None) -> str:
    if p_val is None:
        p_str = "p=N/A"
    elif p_val < 1e-4:
        p_str = "p<0.0001"
    else:
        p_str = f"p={p_val:.4f}"
    if e_val is None:
        return p_str
    e_str = f"e={e_val:.1e}" if e_val >= 10_000 else f"e={e_val:.2f}"
    return f"{p_str} / {e_str}"


def _fmt_usd_delta(value: object) -> str:
    num = _finite_float(value)
    if num is None:
        return "Not logged"
    if num < 0:
        return f"-${abs(num):.4f}"
    if num > 0:
        return f"+${num:.4f}"
    return "$0.0000"


def render_live_proof_markdown(envelope: dict[str, Any]) -> str:
    """Render a signed live-pilot proof envelope as plain-English Markdown."""
    r = envelope["report"]
    k = r["business_kpis"]

    def _fmt(value: object, suffix: str = "", prefix: str = "") -> str:
        if value is None:
            return "Not logged"
        return f"{prefix}{value}{suffix}"

    lines = [
        f"# UniMem Outcome Proof Report — {r['workflow']}",
        "",
        f"- **Source mode:** `{r['source_mode']}`",
        f"- **Date window:** {r['date_window']['start']} to {r['date_window']['end']}",
        f"- **Tasks evaluated:** {r['total_tasks_evaluated']}",
        f"- **Integrity audit:** **{r['integrity_audit']['verdict']}**",
        f"- **Envelope SHA-256:** `{envelope['sha256']}`",
    ]
    if envelope.get("signature"):
        lines.append(f"- **Ed25519 signer:** `{envelope['public_key']}`")
    lines += [
        "",
        "## Business Impact (4 Enterprise KPIs)",
        "",
        "| KPI | Metric | Value |",
        "|---|---|---:|",
        f"| **Time** | Median recall latency | {_fmt(k['time']['median_recall_latency_ms'], ' ms')} |",
        f"| **Time** | Resolution time delta (with vs. without) | "
        f"{_fmt(k['time']['resolution_time_delta_pct'], '%')} |",
        f"| **Cost** | Average context overhead | {_fmt(k['cost']['avg_token_overhead'], ' tokens')} |",
        f"| **Cost** | Cost per resolved task delta | {_fmt_usd_delta(k['cost']['cost_per_task_delta_usd'])} |",
        f"| **Risk** | Harmful rules caught & withdrawn | {k['risk']['harmful_rules_withdrawn']} |",
        f"| **CX** | Ticket reopen / escalation delta | {_fmt(k['cx']['reopen_or_escalation_delta_pts'], ' pts')} |",
        "",
        "## Per-Memory Holdout Results",
        "",
    ]
    per_memory = r.get("per_memory_results") or []
    if per_memory:
        lines.append("| Lesson | Exposures | Control | Effect | 95% CI | Verdict | Audit Receipt |")
        lines.append("|---|---:|---:|---:|---|---|---|")
        for item in per_memory:
            ci = f"[{item['ci_95_pct'][0]:+.1f}%, {item['ci_95_pct'][1]:+.1f}%]" if item["ci_95_pct"] else "N/A"
            lift = f"{item['lift_pct']:+.1f}%" if item["lift_pct"] is not None else "N/A"
            plain_v = item.get("plain_verdict") or item.get("verdict") or "not enough data"
            lines.append(
                f"| `{item['lesson_slug']}` | {item['n_injected']} | {item['n_withheld']} | {lift} | {ci} | "
                f"{plain_v} | `{item['audit_receipt_id']}` |"
            )
    else:
        lines.append("Not enough data yet — no resolved randomized holdout observations in this window.")

    lines += ["", "## Promoted Lessons (Measurably Helped)", ""]
    if r["promoted_lessons"]:
        lines.append("| Lesson | Lift | 95% CI | p-value / e-value | Audit Receipt |")
        lines.append("|---|---:|---|---|---|")
        for item in r["promoted_lessons"]:
            ci = f"[{item['ci_95_pct'][0]:+.1f}%, {item['ci_95_pct'][1]:+.1f}%]" if item["ci_95_pct"] else "N/A"
            pe = _fmt_p_e(item["p_value"], item["e_value"])
            lift = f"{item['lift_pct']:+.1f}%" if item["lift_pct"] is not None else "N/A"
            lines.append(f"| `{item['lesson_slug']}` | {lift} | {ci} | {pe} | `{item['audit_receipt_id']}` |")
    else:
        lines.append("Not enough data or no lessons reached a promoted `HELPS` verdict in this window.")

    lines += ["", "## Withdrawn Lessons (Measurably Hurt)", ""]
    if r["withdrawn_lessons"]:
        lines.append("| Lesson | Impact | 95% CI | p-value / e-value | Audit Receipt |")
        lines.append("|---|---:|---|---|---|")
        for item in r["withdrawn_lessons"]:
            ci = f"[{item['ci_95_pct'][0]:+.1f}%, {item['ci_95_pct'][1]:+.1f}%]" if item["ci_95_pct"] else "N/A"
            pe = _fmt_p_e(item["p_value"], item["e_value"])
            lift = f"{item['lift_pct']:+.1f}%" if item["lift_pct"] is not None else "N/A"
            lines.append(f"| `{item['lesson_slug']}` | {lift} | {ci} | {pe} | `{item['audit_receipt_id']}` |")
    else:
        lines.append("No harmful lessons were caught in this window.")

    if r["integrity_audit"]["warnings"]:
        lines += ["", "## Audit Notes", ""]
        for warning in r["integrity_audit"]["warnings"]:
            lines.append(f"- {warning}")
    return "\n".join(lines) + "\n"


def replay_zendesk_events(
    root: str,
    events: list[dict[str, Any]],
    *,
    window_days: float = 7.0,
    escalation_tags: list[str] | None = None,
    escalate_on_urgent: bool = True,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Ingest Zendesk ticket events and record windowed reopen/escalation outcomes.

    Reuses `hub.connectors.zendesk` signal parsing so local pilot ingestion matches the
    hosted Hub webhook connector exactly. Candidates mature as `succeeded=True` only
    after `window_days` elapses with no reopen, escalation, or bad CSAT signal.
    """
    try:
        from hub.connectors import base as conn_base
        from hub.connectors import zendesk
    except ImportError as exc:
        raise RuntimeError(
            "Zendesk event replay requires the hub.connectors package "
            "(install the full UniMem repository/Hub environment)."
        ) from exc

    if isinstance(window_days, bool) or not isinstance(window_days, (int, float)) or not 0 <= window_days <= 365:
        raise ValueError("window_days must be between 0 and 365")
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cfg = zendesk.validate_config(
        {
            "window_days": float(window_days),
            "escalation_tags": escalation_tags if escalation_tags is not None else ["escalated", "tier2", "tier3"],
            "escalate_on_urgent": escalate_on_urgent,
        }
    )

    pending: dict[str, datetime] = {}
    final_outcomes: dict[str, tuple[bool, str, datetime]] = {}
    events_seen = 0
    for payload in events:
        if not isinstance(payload, dict):
            continue
        events_seen += 1
        sigs = zendesk.signals({}, payload, cfg)
        for sig in sigs:
            occ = sig.occasion_id
            at = sig.at if sig.at.tzinfo else sig.at.replace(tzinfo=timezone.utc)
            if sig.kind == conn_base.CANDIDATE:
                if float(window_days) <= 0:
                    if occ not in final_outcomes:
                        final_outcomes[occ] = (True, sig.note or "solved", at)
                elif occ not in final_outcomes and occ not in pending:
                    pending[occ] = at
            elif sig.kind == conn_base.FAILURE:
                pending.pop(occ, None)
                final_outcomes[occ] = (False, sig.note or "failure", at)
            elif sig.kind == conn_base.REVERSAL:
                solved_at = pending.get(occ)
                if solved_at is not None and at <= solved_at + timedelta(days=float(window_days)):
                    pending.pop(occ, None)
                    final_outcomes[occ] = (False, sig.note or "reopened/escalated inside window", at)
                elif solved_at is None and occ not in final_outcomes:
                    final_outcomes[occ] = (False, sig.note or "escalated before solve", at)

    matured_successes = 0
    still_pending: list[str] = []
    for occ, solved_at in sorted(pending.items()):
        if now >= solved_at + timedelta(days=float(window_days)):
            final_outcomes[occ] = (True, f"no reopen/escalation after {window_days:g}d", now)
            matured_successes += 1
        else:
            still_pending.append(occ)

    recorded = 0
    already_recorded = 0
    conflicts = 0
    reopened_or_escalated = 0
    for occ, (succeeded, _note, _at) in sorted(final_outcomes.items()):
        if not succeeded:
            reopened_or_escalated += 1
        try:
            changed = holdout_io.record_outcome(root, occ, succeeded)
        except holdout_io.ConflictingOutcome:
            conflicts += 1
            continue
        except (ValueError, KeyError):
            continue
        if changed:
            recorded += 1
        else:
            already_recorded += 1

    return {
        "events_seen": events_seen,
        "window_days": float(window_days),
        "outcomes_finalized": len(final_outcomes),
        "matured_successes": matured_successes,
        "failures_reopened_or_escalated": reopened_or_escalated,
        "outcomes_recorded": recorded,
        "already_recorded": already_recorded,
        "conflicts": conflicts,
        "pending_in_window": len(still_pending),
        "pending_occasions": still_pending[:50],
    }
