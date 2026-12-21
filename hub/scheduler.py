from __future__ import annotations

import asyncio
import logging

from hub import alerts, events, monitors
from hub.db import operator_session_scope as session_scope

logger = logging.getLogger(__name__)


async def _sweep_once(session_factory) -> None:
    async with session_scope(session_factory) as session:
        await alerts.check_rules(session)


async def run(session_factory, *, interval_seconds: int, stop_event: asyncio.Event) -> None:
    """Calls `_sweep_once` every `interval_seconds` until `stop_event` is set."""
    while not stop_event.is_set():
        try:
            await _sweep_once(session_factory)
        except Exception:
            logger.exception("alert scheduler sweep failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass


async def _deliver_webhooks_once(
    session_factory,
    *,
    signing_key: str,
    cipher,
    batch_size: int,
    allowlist=None,
    allow_insecure_http: bool = False,
) -> None:
    transport = events.http_transport(allowlist=allowlist, allow_insecure_http=allow_insecure_http)
    if events.deliver_pending is events._ORIGINAL_DELIVER_PENDING:
        result = await events.deliver_pending_decoupled(
            session_factory,
            transport,
            signing_key=signing_key,
            limit=batch_size,
            cipher=cipher,
        )
    else:
        async with session_scope(session_factory) as session:
            result = await events.deliver_pending(
                session,
                transport,
                signing_key=signing_key,
                limit=batch_size,
                cipher=cipher,
            )
    if result.attempted:
        logger.info(
            "webhook scheduler: attempted=%d delivered=%d retrying=%d gave_up=%d deferred=%d",
            result.attempted,
            result.delivered,
            result.retrying,
            result.gave_up,
            result.deferred,
        )


async def run_event_monitor(session_factory, *, interval_seconds: int, stop_event: asyncio.Event) -> None:
    """Materialize transition-based events before the delivery loop sends them."""
    while not stop_event.is_set():
        try:
            result = await monitors.scan_due(session_factory)
            if result["scanned"] or result["failed"]:
                logger.info("event monitor sweep: %s", result)
        except Exception:
            logger.exception("event monitor scheduler sweep failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass


async def run_webhook_delivery(
    session_factory,
    *,
    interval_seconds: int,
    stop_event: asyncio.Event,
    signing_key: str,
    cipher,
    batch_size: int = 100,
    allowlist=None,
    allow_insecure_http: bool = False,
) -> None:
    while not stop_event.is_set():
        try:
            await _deliver_webhooks_once(
                session_factory,
                signing_key=signing_key,
                cipher=cipher,
                batch_size=batch_size,
                allowlist=allowlist,
                allow_insecure_http=allow_insecure_http,
            )
        except Exception:
            logger.exception("webhook delivery scheduler sweep failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass


async def run_connector_sweep(session_factory, *, interval_seconds: int, stop_event: asyncio.Event) -> None:
    from hub import billing
    from hub.connectors import service

    while not stop_event.is_set():
        try:
            finalized = await service.finalize_matured(session_factory)
            if finalized:
                logger.info("connector sweep: finalized %d outcome(s)", finalized)
        except Exception:
            logger.exception("connector sweep failed")
        try:
            pruned = await billing.prune_processed_webhook_events(session_factory)
            if pruned:
                logger.info("webhook ledger sweep: pruned %d expired event(s)", pruned)
        except Exception:
            logger.exception("webhook ledger sweep failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass
