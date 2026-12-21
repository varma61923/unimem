from __future__ import annotations

import importlib.util
import math
import pathlib
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from hub import crud, monitors, plans
from hub.db import operator_session_scope, session_scope
from hub.models import HOLDOUT_EVIDENCE_TRIGGER_DDL, HoldoutObservation, Organization, WebhookDelivery, WebhookEndpoint
from unimem import experiment

NOW = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)


async def _org_with_endpoint(session_factory, event_names: list[str]) -> str:
    async with session_scope(session_factory) as session:
        org = Organization(name=f"monitor-{uuid.uuid4().hex[:8]}", holdout_salt="monitor-salt", holdout_rate=0.5)
        session.add(org)
        await session.flush()
        session.add(
            WebhookEndpoint(
                org_id=org.id,
                url="https://receiver.example/hooks/unimem",
                events=event_names,
                enabled=True,
            )
        )
        return org.id


async def _delivery_rows(session_factory, org_id: str, event_type: str):
    async with session_scope(session_factory) as session:
        return (
            (
                await session.execute(
                    select(WebhookDelivery)
                    .where(
                        WebhookDelivery.org_id == org_id,
                        WebhookDelivery.event_type == event_type,
                    )
                    .order_by(WebhookDelivery.sequence)
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_experiment_verdict_is_emitted_once_per_evidence_transition(session_factory, monkeypatch):
    org_id = await _org_with_endpoint(session_factory, ["experiment.verdict"])
    trace_id = str(uuid.uuid4())
    state = {"key": ("evidence-v1",), "verdict": experiment.VERDICT_HELPS}

    async def fake_evidence_key(session, scoped_org_id):
        assert scoped_org_id == org_id
        return state["key"]

    async def fake_causal_effects(session, scoped_org_id):
        assert scoped_org_id == org_id
        return {
            "integrity": {"effects_readable": True},
            "effects": [
                {
                    "trace_id": trace_id,
                    "verdict": state["verdict"],
                    "effect": 0.125,
                    "p_value": 0.031,
                    "n_injected": 40,
                    "n_withheld": 39,
                }
            ],
        }

    monkeypatch.setattr(crud, "_evidence_key", fake_evidence_key)
    monkeypatch.setattr(crud, "causal_effects", fake_causal_effects)

    first = await monitors.scan_due(session_factory, now=NOW)
    assert first["experiment_verdicts"] == 1
    rows = await _delivery_rows(session_factory, org_id, "experiment.verdict")
    assert len(rows) == 1
    assert rows[0].payload == {
        "trace_id": trace_id,
        "verdict": experiment.VERDICT_HELPS,
        "effect": 0.125,
        "p_value": 0.031,
        "n_treated": 40,
        "n_control": 39,
        "underpowered": False,
    }

    repeat = await monitors.scan_due(session_factory, now=NOW)
    assert repeat["experiment_verdicts"] == 0
    assert len(await _delivery_rows(session_factory, org_id, "experiment.verdict")) == 1

    state["key"] = ("evidence-v2",)
    state["verdict"] = experiment.VERDICT_HURTS
    transition = await monitors.scan_due(session_factory, now=NOW)
    assert transition["experiment_verdicts"] == 1
    rows = await _delivery_rows(session_factory, org_id, "experiment.verdict")
    assert [row.payload["verdict"] for row in rows] == [experiment.VERDICT_HELPS, experiment.VERDICT_HURTS]


@pytest.mark.asyncio
async def test_usage_limit_event_is_emitted_only_on_crossings(session_factory, monkeypatch):
    org_id = await _org_with_endpoint(session_factory, ["usage.limit_reached"])
    usage = {"used": 10}

    async def fake_entitlements(session, scoped_org_id):
        assert scoped_org_id == org_id
        return {
            "commons_queries": {"used": 0, "allowance": plans.UNLIMITED},
            "traces": {"used": usage["used"], "limit": 10},
            "agents": {"active": 0, "limit": plans.UNLIMITED},
        }

    monkeypatch.setattr(crud, "entitlements", fake_entitlements)

    assert (await monitors.scan_due(session_factory, now=NOW))["usage_limits"] == 1
    assert (await monitors.scan_due(session_factory, now=NOW))["usage_limits"] == 0
    usage["used"] = 9
    assert (await monitors.scan_due(session_factory, now=NOW))["usage_limits"] == 0
    usage["used"] = 10
    assert (await monitors.scan_due(session_factory, now=NOW))["usage_limits"] == 1

    rows = await _delivery_rows(session_factory, org_id, "usage.limit_reached")
    assert len(rows) == 2
    assert all(row.payload == {"metric": "traces", "limit": 10, "used": 10} for row in rows)


@pytest.mark.asyncio
async def test_monitor_event_payloads_never_contain_non_finite_numbers(session_factory, monkeypatch):
    org_id = await _org_with_endpoint(session_factory, ["experiment.verdict"])
    trace_id = str(uuid.uuid4())

    async def fake_evidence_key(session, scoped_org_id):
        return ("evidence-nonfinite",)

    async def fake_causal_effects(session, scoped_org_id):
        return {
            "integrity": {"effects_readable": True},
            "effects": [
                {
                    "trace_id": trace_id,
                    "verdict": experiment.VERDICT_UNDERPOWERED,
                    "effect": math.nan,
                    "p_value": math.inf,
                    "n_injected": 1,
                    "n_withheld": 1,
                }
            ],
        }

    monkeypatch.setattr(crud, "_evidence_key", fake_evidence_key)
    monkeypatch.setattr(crud, "causal_effects", fake_causal_effects)
    assert (await monitors.scan_due(session_factory, now=NOW))["experiment_verdicts"] == 1
    rows = await _delivery_rows(session_factory, org_id, "experiment.verdict")
    assert rows[0].payload["effect"] is None
    assert rows[0].payload["p_value"] is None
    assert rows[0].payload["underpowered"] is True


@pytest.mark.asyncio
async def test_monitor_ignores_orgs_without_matching_subscriptions(session_factory, monkeypatch):
    await _org_with_endpoint(session_factory, ["trace.created"])

    async def fail_if_scanned(*args, **kwargs):
        raise AssertionError("unsubscribed orgs must not pay for causal scans")

    monkeypatch.setattr(crud, "causal_effects", fail_if_scanned)
    result = await monitors.scan_due(session_factory, now=NOW)
    assert result["failed"] == 0
    async with session_scope(session_factory) as session:
        count = await session.scalar(select(func.count()).select_from(WebhookDelivery))
    assert count == 0


@pytest.mark.asyncio
async def test_evidence_key_changes_when_equal_count_evidence_is_replaced(session_factory):
    org_id = await _org_with_endpoint(session_factory, ["experiment.verdict"])
    trace_id = str(uuid.uuid4())
    resolved = NOW

    async with operator_session_scope(session_factory, org_id=org_id) as session:
        session.add(
            HoldoutObservation(
                org_id=org_id,
                trace_id=trace_id,
                occasion_id="occasion-replaced",
                injected=True,
                succeeded=True,
                salt="monitor-salt",
                assignment_rate=0.5,
                created_at=NOW,
                resolved_at=resolved,
            )
        )

    async def evidence_key():
        async with operator_session_scope(session_factory, org_id=org_id) as session:
            return await crud._evidence_key(session, org_id)

    first = await evidence_key()
    async with operator_session_scope(session_factory, org_id=org_id) as session:
        row = (
            await session.execute(
                select(HoldoutObservation).where(
                    HoldoutObservation.org_id == org_id,
                    HoldoutObservation.occasion_id == "occasion-replaced",
                )
            )
        ).scalar_one()
        await session.delete(row)
        await session.flush()
        session.add(
            HoldoutObservation(
                org_id=org_id,
                trace_id=trace_id,
                occasion_id="occasion-replaced",
                injected=True,
                succeeded=False,
                salt="monitor-salt",
                assignment_rate=0.5,
                created_at=NOW,
                resolved_at=resolved,
            )
        )
    second = await evidence_key()

    # Count and max-resolution aggregates alone cannot distinguish this retention
    # deletion plus later outcome from the original evidence; the revision can.
    assert first[:4] == second[:4]
    assert first != second


@pytest.mark.asyncio
async def test_evidence_key_changes_when_new_resolved_evidence_is_inserted(session_factory):
    org_id = await _org_with_endpoint(session_factory, ["experiment.verdict"])
    trace_id = str(uuid.uuid4())

    async def insert_outcome(occasion_id: str) -> None:
        async with operator_session_scope(session_factory, org_id=org_id) as session:
            session.add(
                HoldoutObservation(
                    org_id=org_id,
                    trace_id=trace_id,
                    occasion_id=occasion_id,
                    injected=True,
                    succeeded=True,
                    salt="monitor-salt",
                    assignment_rate=0.5,
                    created_at=NOW,
                    resolved_at=NOW,
                )
            )

    async def evidence_key():
        async with operator_session_scope(session_factory, org_id=org_id) as session:
            return await crud._evidence_key(session, org_id)

    await insert_outcome("occasion-first")
    first = await evidence_key()
    await insert_outcome("occasion-second")
    second = await evidence_key()

    assert first[:4] == second[:4]
    assert second[-1] > first[-1]


def test_holdout_revision_trigger_ddl_matches_create_all():
    path = (
        pathlib.Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "aa17f3c9d642_holdout_evidence_revision.py"
    )
    spec = importlib.util.spec_from_file_location("holdout_evidence_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TRIGGER_DDL == HOLDOUT_EVIDENCE_TRIGGER_DDL


@pytest.mark.asyncio
async def test_long_trace_ids_with_shared_prefix_do_not_collide(session_factory, monkeypatch):
    org_id = await _org_with_endpoint(session_factory, ["experiment.verdict"])
    prefix = "t" * 165
    trace_a = f"{prefix}-a"
    trace_b = f"{prefix}-b"

    async def fake_evidence_key(_session, _org_id):
        return ("evidence-long-prefix",)

    async def fake_causal_effects(_session, _org_id):
        return {
            "integrity": {"effects_readable": True},
            "effects": [
                {"trace_id": trace_a, "verdict": experiment.VERDICT_HELPS, "n_injected": 10, "n_withheld": 10},
                {"trace_id": trace_b, "verdict": experiment.VERDICT_HELPS, "n_injected": 10, "n_withheld": 10},
            ],
        }

    monkeypatch.setattr(crud, "_evidence_key", fake_evidence_key)
    monkeypatch.setattr(crud, "causal_effects", fake_causal_effects)

    result = await monitors.scan_due(session_factory, now=NOW)
    assert result["experiment_verdicts"] == 2
    rows = await _delivery_rows(session_factory, org_id, "experiment.verdict")
    assert {row.payload["trace_id"] for row in rows} == {trace_a, trace_b}
