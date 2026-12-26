"""Tests for goal workstreams: Zendesk windowed pilot, opt-in usage telemetry,
SharePoint read-only connector, edge lesson transfer, coding outcomes report,
and Growth $0.50 overage / Ed25519 signing / currency-free hub.plans."""

from __future__ import annotations

import json
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

from benchmarks import edge_lesson_transfer
from scripts import coding_outcomes_report, reproduce_locomo_and_latency
from unimem import holdout_io, offline, pilot_live, telemetry
from unimem.connectors import knowledge


def test_growth_and_team_overage_is_fifty_cents_per_1k_and_plans_currency_free():
    plans = pytest.importorskip("hub.plans")
    assert plans.get("growth").recall_overage_per_1k_usd == pytest.approx(0.50)
    assert plans.get("team").recall_overage_per_1k_usd == pytest.approx(0.50)
    usage = plans.recall_usage_summary(plans.get("growth"), 102_000)
    assert usage["overage_recalls"] == 2_000
    assert usage["estimated_overage_usd"] == pytest.approx(1.00)
    source = pathlib.Path(plans.__file__).read_text(encoding="utf-8")
    for symbol in ("$", "USD", "EUR", "GBP"):
        assert symbol not in source


def test_zendesk_escalation_tags_and_urgent_priority_signals():
    conn_base = pytest.importorskip("hub.connectors.base")
    zendesk = pytest.importorskip("hub.connectors.zendesk")
    cfg = zendesk.validate_config(
        {"window_days": 7, "escalation_tags": ["Tier2", "Escalated"], "escalate_on_urgent": True}
    )
    assert cfg["escalation_tags"] == ["escalated", "tier2"]

    tag_event = {
        "id": "evt-tag-1",
        "type": "zen:event-type:ticket.tags_changed",
        "time": "2026-12-20T10:00:00Z",
        "detail": {"id": "42"},
        "event": {"tags_added": ["tier2"]},
    }
    [sig] = zendesk.signals({}, tag_event, cfg)
    assert sig.kind == conn_base.REVERSAL and sig.occasion_id == "42"

    prio_event = {
        "id": "evt-prio-1",
        "type": "zen:event-type:ticket.priority_changed",
        "time": "2026-12-20T11:00:00Z",
        "detail": {"id": "42"},
        "event": {"previous": "HIGH", "current": "URGENT"},
    }
    [psig] = zendesk.signals({}, prio_event, cfg)
    assert psig.kind == conn_base.REVERSAL and psig.occasion_id == "42"

    # Backward compatibility: default config ignores tags and priority changes.
    default_cfg = zendesk.validate_config({})
    assert zendesk.signals({}, tag_event, default_cfg) == []
    assert zendesk.signals({}, prio_event, default_cfg) == []


def test_replay_zendesk_events_window_maturity_and_reopen(tmp_path):
    pytest.importorskip("hub.connectors.zendesk")
    root = str(tmp_path)
    (tmp_path / "memory" / "traces").mkdir(parents=True)
    (tmp_path / "memory" / "lessons").mkdir(parents=True)
    cfg = holdout_io.configure(root, rate=0.5)
    for tid in ("101", "102", "103", "104"):
        holdout_io.assign_and_log(root, ["verify-owner"], occasion_id=tid, rate=0.5, salt=cfg.salt)

    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    events = [
        # 101: solved at t0 -> matured past 7d window -> success
        {
            "id": "e1",
            "type": "zen:event-type:ticket.status_changed",
            "time": t0.isoformat(),
            "detail": {"id": "101"},
            "event": {"previous": "OPEN", "current": "SOLVED"},
        },
        # 102: solved at t0, reopened at t0+2d -> failure
        {
            "id": "e2",
            "type": "zen:event-type:ticket.status_changed",
            "time": t0.isoformat(),
            "detail": {"id": "102"},
            "event": {"previous": "OPEN", "current": "SOLVED"},
        },
        {
            "id": "e3",
            "type": "zen:event-type:ticket.status_changed",
            "time": (t0 + timedelta(days=2)).isoformat(),
            "detail": {"id": "102"},
            "event": {"previous": "SOLVED", "current": "OPEN"},
        },
        # 103: solved at t0, escalated by tag at t0+1d -> failure
        {
            "id": "e4",
            "type": "zen:event-type:ticket.status_changed",
            "time": t0.isoformat(),
            "detail": {"id": "103"},
            "event": {"previous": "OPEN", "current": "SOLVED"},
        },
        {
            "id": "e5",
            "type": "zen:event-type:ticket.tags_changed",
            "time": (t0 + timedelta(days=1)).isoformat(),
            "detail": {"id": "103"},
            "event": {"previous": ["billing"], "current": ["billing", "tier2"]},
        },
        # 104: solved at t0+6d -> still pending at t0+8d
        {
            "id": "e6",
            "type": "zen:event-type:ticket.status_changed",
            "time": (t0 + timedelta(days=6)).isoformat(),
            "detail": {"id": "104"},
            "event": {"previous": "OPEN", "current": "SOLVED"},
        },
    ]
    summary = pilot_live.replay_zendesk_events(
        root,
        events,
        window_days=7,
        as_of=t0 + timedelta(days=8),
    )
    assert summary["matured_successes"] == 1
    assert summary["failures_reopened_or_escalated"] == 2
    assert summary["pending_in_window"] == 1
    assert summary["outcomes_recorded"] == 3
    outcomes = holdout_io.read_outcomes(root)
    assert outcomes["101"] is True
    assert outcomes["102"] is False
    assert outcomes["103"] is False
    assert "104" not in outcomes


def test_usage_telemetry_off_by_default_content_free_and_https_only(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("UNIMEM_USAGE_TELEMETRY", raising=False)
    monkeypatch.delenv("UNIMEM_USAGE_TELEMETRY_ENDPOINT", raising=False)
    monkeypatch.delenv("UNIMEM_OFFLINE", raising=False)

    assert telemetry.usage_telemetry_enabled() is False
    res_disabled = telemetry.send_usage_ping("weekly_active", surface="cli")
    assert res_disabled["sent"] is False and res_disabled["reason"] == "disabled_by_default"

    payload = telemetry.build_usage_payload("install", surface="cli")
    assert set(payload.keys()) == {
        "schema",
        "event",
        "instance_id",
        "week",
        "unimem_version",
        "python_minor",
        "os_family",
        "surface",
    }
    assert payload["schema"] == telemetry.USAGE_SCHEMA

    telemetry.set_usage_telemetry(True)
    assert telemetry.usage_telemetry_enabled() is True
    with pytest.raises(ValueError, match="https://"):
        telemetry.send_usage_ping("weekly_active", endpoint="http://insecure.example.com/collect")

    monkeypatch.setenv("UNIMEM_OFFLINE", "1")
    assert telemetry.usage_telemetry_enabled() is False
    assert telemetry.send_usage_ping("weekly_active")["reason"] == "offline_mode"
    monkeypatch.delenv("UNIMEM_OFFLINE", raising=False)
    offline_state = telemetry.set_usage_telemetry(False, reset_id=True)
    assert offline_state["enabled"] is False and offline_state["has_instance_id"] is False
    _ = offline


def test_pilot_live_rejects_rsa_signing_key_and_formats_not_enough_data(tmp_path):
    root = str(tmp_path)
    (tmp_path / "memory" / "traces").mkdir(parents=True)
    (tmp_path / "memory" / "lessons").mkdir(parents=True)
    env = pilot_live.build_live_proof_report(
        root,
        workflow="empty-ci",
        source_mode="live",
        telemetry_rows=[
            {"arm": "treatment", "cost_usd": 0.01},
            {"arm": "control", "cost_usd": 0.052},
        ],
    )
    md = pilot_live.render_live_proof_markdown(env)
    assert "not enough data" in md.lower()
    assert "-$0.0420" in md and "$-" not in md

    serialization = pytest.importorskip("cryptography.hazmat.primitives.serialization")
    rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pem = rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    with pytest.raises(ValueError, match="Ed25519"):
        pilot_live.build_live_proof_report(root, workflow="test", source_mode="live", signing_key_pem=rsa_pem)


def test_sharepoint_connector_preserves_permissions_and_blocks_anonymous_and_traversal(tmp_path, monkeypatch):
    monkeypatch.delenv("UNIMEM_OFFLINE", raising=False)
    with pytest.raises(ValueError, match="site_id/drive_id/item_id"):
        knowledge.sync(str(tmp_path), "sharepoint", "../etc/passwd", token="SP_TOKEN", context=["team:a"])

    anon_perms = json.dumps({"value": [{"id": "p1", "roles": ["read"], "link": {"scope": "anonymous"}}]})
    with pytest.raises(ValueError, match="anonymous sharing link"):
        knowledge.sync(
            str(tmp_path),
            "sharepoint",
            "contoso.sharepoint.com,s1,w1/drv1/itm1",
            token="SP_TOKEN",
            context=["team:a"],
            fetch=lambda url: anon_perms if url.endswith("/permissions") else "Hello SharePoint",
        )

    scoped_perms = json.dumps(
        {
            "value": [
                {
                    "id": "p2",
                    "roles": ["read"],
                    "link": {"scope": "organization"},
                    "grantedToV2": {"group": {"id": "grp-tier1", "displayName": "Tier 1"}},
                }
            ]
        }
    )
    res = knowledge.sync(
        str(tmp_path),
        "sharepoint",
        "contoso.sharepoint.com,s1,w1/drv1/itm1",
        token="SP_TOKEN",
        context=["team:tier1"],
        replace_snapshot=True,
        fetch=lambda url: scoped_perms if url.endswith("/permissions") else "Support SLA is 4 hours.",
    )
    assert res["permission_mode"] == "read_only_acl_metadata"
    assert res["acl_enforced_at_query_time"] is False
    assert res["permissions_count"] == 1


def test_edge_lesson_transfer_enforces_8b_cap_and_computes_cis_and_cost():
    tasks = [
        {"id": "t1", "context": "Policy doc A", "question": "What endpoint?", "expected": "v2"},
        {"id": "t2", "context": "Policy doc B", "question": "What status?", "expected": "approved"},
        {"id": "t3", "context": "Policy doc C", "question": "What timeout?", "expected": "30s"},
    ]
    with pytest.raises(ValueError, match="<= 8B"):
        edge_lesson_transfer.evaluate(
            tasks=tasks,
            lessons_text="Use v2.",
            small_model="big-70b",
            small_model_params_b=70.0,
            teacher_model="teacher",
            budgets=[1500],
            call_fn=lambda _p: {"answer": "v2", "prompt_tokens": 100, "completion_tokens": 5},
        )

    def mock_call(payload):
        if payload["condition"] == "with_lessons":
            return {"answer": "v2 approved 30s", "prompt_tokens": 420, "completion_tokens": 6}
        return {"answer": "unknown", "prompt_tokens": 350, "completion_tokens": 6}

    report = edge_lesson_transfer.evaluate(
        tasks=tasks,
        lessons_text="Always verify v2, approved, 30s.",
        small_model="qwen2.5:7b-instruct",
        small_model_params_b=7.0,
        teacher_model="teacher-large",
        budgets=[1500, 6700],
        call_fn=mock_call,
        price_per_1m_input=0.20,
        price_per_1m_output=0.60,
        source_mode="synthetic_test",
    )
    assert report["arms"]["with_lessons@1500"]["accuracy"] == 1.0
    assert report["arms"]["without_lessons@1500"]["accuracy"] == 0.0
    assert report["paired_deltas"]["1500"]["delta_accuracy"] == 1.0
    assert report["arms"]["with_lessons@1500"]["cost_per_correct_usd"] > 0
    md = edge_lesson_transfer.render_markdown(report)
    assert "Edge Lesson-Transfer Experiment" in md


def test_coding_outcomes_report_and_repro_check_env(tmp_path):
    store = tmp_path / "store"
    out_json = tmp_path / "out.json"
    out_md = tmp_path / "out.md"
    rc = coding_outcomes_report.main(
        [
            "--dest",
            str(store),
            "--record-occasion",
            "pr-286-check",
            "--candidates",
            "verify-owner",
            "--ci-conclusion",
            "success",
            "--no-gh",
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    md = out_md.read_text(encoding="utf-8")
    assert "not enough data" in md.lower()
    env_info = reproduce_locomo_and_latency._check_env(tmp_path / "missing_locomo.json")
    assert env_info["ready_for_full_repro"] is False
    assert env_info["hardware"]["logical_cores"] >= 1
