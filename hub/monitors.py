"""Asynchronous monitors that turn state transitions into webhook events.

The event queue is durable, but the conditions behind some event types are not
single writes. An experiment reaches a verdict as evidence accumulates, and an
entitlement is crossed as usage changes. These monitors own the transition
state so replicas emit each transition once without holding write-path locks.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from hub import crud, events, plans
from hub.db import operator_session_scope
from hub.models import EventMonitorState, Organization, WebhookEndpoint
from unimem import experiment

logger = logging.getLogger(__name__)

_EMITTED_VERDICTS = frozenset(
    (
        experiment.VERDICT_HELPS,
        experiment.VERDICT_HURTS,
        experiment.VERDICT_NO_EFFECT,
        experiment.VERDICT_UNDERPOWERED,
    )
)

_USAGE_SPECS = {
    "commons_queries": ("used", "allowance"),
    "traces": ("used", "limit"),
    "agents": ("active", "limit"),
}


async def _advisory_org_lock(session: AsyncSession, org_id: str) -> None:
    # This serializes monitor replicas for one tenant without locking the
    # organizations row, so ordinary trace/outcome writes are never blocked by
    # an expensive causal scan.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:org_id, 0))"), {"org_id": org_id})


async def _state(session: AsyncSession, org_id: str, key: str) -> EventMonitorState | None:
    return await session.get(EventMonitorState, (org_id, key))


async def _set_state(
    session: AsyncSession,
    org_id: str,
    key: str,
    value: str,
    payload: dict,
    moment: datetime,
    *,
    existing: EventMonitorState | None = None,
) -> tuple[bool, EventMonitorState | None]:
    row = existing if existing is not None else await _state(session, org_id, key)
    previous = row
    if row is not None and row.state_value == value:
        return False, previous
    if row is None:
        row = EventMonitorState(org_id=org_id, state_key=key, state_value=value, payload=payload, updated_at=moment)
        session.add(row)
    else:
        row.state_value = value
        row.payload = payload
        row.updated_at = moment
    await session.flush()
    return True, previous


def _round_metric(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
        return None
    return round(float(value), 6)


def _evidence_fingerprint(key: tuple) -> str:
    encoded = json.dumps(key, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def scan_experiment_verdicts(
    session: AsyncSession,
    org: Organization,
    *,
    now: datetime | None = None,
) -> int:
    """Emit one `experiment.verdict` per verdict transition."""
    if not org.holdout_salt:
        return 0
    moment = now or datetime.now(timezone.utc)
    evidence_key = await crud._evidence_key(session, org.id)
    fingerprint = _evidence_fingerprint(evidence_key)
    scan_key = "experiment-verdict-scan"
    scan_state = await _state(session, org.id, scan_key)
    if scan_state is not None and scan_state.state_value == fingerprint:
        return 0

    causal = await crud.causal_effects(session, org.id)
    if not (causal.get("integrity") or {}).get("effects_readable", True):
        return 0

    emitted = 0
    for effect in causal.get("effects", []):
        verdict = effect.get("verdict")
        trace_id = effect.get("trace_id")
        if verdict not in _EMITTED_VERDICTS or not isinstance(trace_id, str) or not trace_id:
            continue
        payload = {
            "trace_id": trace_id,
            "verdict": verdict,
            "effect": _round_metric(effect.get("effect")),
            "p_value": _round_metric(effect.get("p_value")),
            "n_treated": int(effect.get("n_injected") or 0),
            "n_control": int(effect.get("n_withheld") or 0),
            "underpowered": verdict == experiment.VERDICT_UNDERPOWERED,
        }
        verdict_digest = hashlib.sha256(f"{org.holdout_salt}:{trace_id}".encode("utf-8")).hexdigest()
        key = f"experiment-verdict:{verdict_digest}"
        changed, _ = await _set_state(session, org.id, key, verdict, payload, moment)
        if not changed:
            continue
        await events.emit(session, org.id, "experiment.verdict", payload, now=moment)
        emitted += 1
    await _set_state(session, org.id, scan_key, fingerprint, {}, moment, existing=scan_state)
    return emitted


async def scan_usage_limits(
    session: AsyncSession,
    org: Organization,
    *,
    now: datetime | None = None,
) -> int:
    """Emit `usage.limit_reached` when supported usage crosses into exhaustion."""
    moment = now or datetime.now(timezone.utc)
    entitlements = await crud.entitlements(session, org.id)
    emitted = 0
    for metric, (used_key, limit_key) in _USAGE_SPECS.items():
        values = entitlements.get(metric) or {}
        limit = values.get(limit_key)
        used = values.get(used_key)
        if (
            isinstance(limit, bool)
            or isinstance(used, bool)
            or not isinstance(limit, int)
            or not isinstance(used, int)
            or limit in (plans.UNLIMITED, 0)
        ):
            continue
        exhausted = used >= limit
        state_value = "at_limit" if exhausted else "below_limit"
        payload = {"metric": metric, "limit": limit, "used": used}
        key = f"usage-limit:{metric}"
        changed, row = await _set_state(session, org.id, key, state_value, payload, moment)
        if not changed:
            continue
        crossed = row is not None and exhausted
        first_observed_exhausted = row is None and exhausted
        if crossed or first_observed_exhausted:
            await events.emit(session, org.id, "usage.limit_reached", payload, now=moment)
            emitted += 1
    return emitted


async def _subscriptions(session: AsyncSession) -> dict[str, set[str]]:
    rows = await session.execute(
        select(WebhookEndpoint.org_id, WebhookEndpoint.events).where(WebhookEndpoint.enabled.is_(True))
    )
    subscribed: dict[str, set[str]] = {}
    for org_id, event_names in rows:
        subscribed.setdefault(org_id, set()).update(event_names or [])
    return subscribed


async def scan_due(session_factory, *, now: datetime | None = None) -> dict[str, int]:
    """Scan every org with a relevant enabled endpoint.

    Each org is scanned in its own transaction. The advisory lock serializes
    replicas without blocking that org's write path, and a failing tenant does
    not prevent independent tenants from being scanned.
    """
    async with operator_session_scope(session_factory) as session:
        subscribed = await _subscriptions(session)
        wanted = {
            org_id
            for org_id, event_names in subscribed.items()
            if "experiment.verdict" in event_names or "usage.limit_reached" in event_names
        }
        if not wanted:
            return {"scanned": 0, "experiment_verdicts": 0, "usage_limits": 0, "failed": 0}
        orgs = {
            org.id: org
            for org in (
                await session.execute(select(Organization).where(Organization.id.in_(sorted(wanted))))
            ).scalars()
        }

    totals = {"scanned": 0, "experiment_verdicts": 0, "usage_limits": 0, "failed": 0}
    for org_id in sorted(wanted):
        if org_id not in orgs:
            continue
        try:
            async with operator_session_scope(session_factory, org_id=org_id) as session:
                await _advisory_org_lock(session, org_id)
                org = await session.get(Organization, org_id)
                if org is None:
                    continue
                names = subscribed.get(org_id, set())
                totals["scanned"] += 1
                if "experiment.verdict" in names:
                    totals["experiment_verdicts"] += await scan_experiment_verdicts(session, org, now=now)
                if "usage.limit_reached" in names:
                    totals["usage_limits"] += await scan_usage_limits(session, org, now=now)
        except Exception:  # noqa: BLE001 - one tenant must not disable the fleet-wide monitor
            totals["failed"] += 1
            logger.exception("event monitor scan failed", extra={"org_id": org_id})
    return totals
