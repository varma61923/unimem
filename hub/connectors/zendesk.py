"""Zendesk: ticket events -> signals."""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from datetime import datetime, timezone

from hub.connectors import base

name = "zendesk"

_SOLVED = {"SOLVED", "CLOSED"}
_STATUS = "zen:event-type:ticket.status_changed"
_CSAT = "zen:event-type:ticket.csat_received"
_TAGS = "zen:event-type:ticket.tags_changed"
_PRIORITY = "zen:event-type:ticket.priority_changed"


def validate_config(config: object) -> dict:
    cleaned = base.common_config(config, allowed={"escalation_tags", "escalate_on_urgent"})
    tags = cleaned.get("escalation_tags")
    if tags is not None:
        if (
            not isinstance(tags, list)
            or len(tags) > 50
            or any(not isinstance(t, str) or not t.strip() or len(t.strip()) > 64 for t in tags)
        ):
            raise base.ConfigError("escalation_tags must be a list of up to 50 non-empty tag names")
        cleaned["escalation_tags"] = sorted({t.strip().lower() for t in tags})
    else:
        cleaned["escalation_tags"] = []
    urgent = cleaned.get("escalate_on_urgent", False)
    if not isinstance(urgent, bool):
        raise base.ConfigError("escalate_on_urgent must be a boolean")
    cleaned["escalate_on_urgent"] = urgent
    return cleaned


def verify(headers: Mapping[str, str], body: bytes, secret: str, *, now: datetime) -> None:
    signature = base.header(headers, "x-zendesk-webhook-signature")
    stamp = base.header(headers, "x-zendesk-webhook-signature-timestamp")
    if not signature or not stamp:
        raise base.SignatureError("missing Zendesk signature headers")
    expected = base64.b64encode(
        hmac.new(secret.encode("utf-8"), stamp.encode("utf-8") + body, hashlib.sha256).digest()
    ).decode("ascii")
    if not base.constant_time_equal(expected, signature):
        raise base.SignatureError("Zendesk signature does not match")
    try:
        signed_at = base.parse_timestamp(stamp)
    except ValueError:
        raise base.SignatureError("unreadable Zendesk signature timestamp") from None
    current = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if abs((current - signed_at).total_seconds()) > base.TOLERANCE_SECONDS:
        raise base.SignatureError("Zendesk signature timestamp outside the replay window")


def delivery_id(headers: Mapping[str, str], payload: dict) -> str:
    """The event's own uuid, from the (already authenticated) payload."""
    try:
        return base.clean_id(payload.get("id"), "event id")
    except ValueError as exc:
        raise base.SignatureError(str(exc), status=400) from None


def signals(headers: Mapping[str, str], payload: dict, config: dict) -> list[base.Signal]:
    kind = payload.get("type")
    if kind not in (_STATUS, _CSAT, _TAGS, _PRIORITY):
        return []
    detail, event = payload.get("detail"), payload.get("event")
    if not isinstance(detail, dict) or not isinstance(event, dict):
        raise ValueError("detail and event must be objects")
    prefix = config.get("occasion_prefix", "")
    occasion = prefix + base.clean_id(detail.get("id"), "detail.id")
    event_id = base.clean_id(payload.get("id"), "event id")
    at = base.parse_timestamp(str(payload.get("time") or "")) if payload.get("time") else datetime.now(timezone.utc)

    if kind == _STATUS:
        current = str(event.get("current") or "").upper()
        previous = str(event.get("previous") or "").upper()
        if current in _SOLVED and previous not in _SOLVED:
            return [base.Signal(base.CANDIDATE, occasion, at, event_id, note=f"{previous or '?'} -> {current}")]
        if previous in _SOLVED and current and current not in _SOLVED:
            return [base.Signal(base.REVERSAL, occasion, at, event_id, note=f"reopened ({previous} -> {current})")]
        return []

    if kind == _TAGS:
        configured = {str(t).strip().lower() for t in (config.get("escalation_tags") or []) if str(t).strip()}
        if not configured:
            return []
        added_raw = event.get("tags_added")
        if added_raw is None:
            current_tags = {str(t).strip().lower() for t in (event.get("current") or []) if isinstance(t, str)}
            prev_tags = {str(t).strip().lower() for t in (event.get("previous") or []) if isinstance(t, str)}
            added_tags = current_tags - prev_tags
        elif isinstance(added_raw, list):
            added_tags = {str(t).strip().lower() for t in added_raw if isinstance(t, str)}
        else:
            return []
        matched = sorted(added_tags & configured)
        if matched:
            return [
                base.Signal(
                    base.REVERSAL,
                    occasion,
                    at,
                    event_id,
                    note=f"escalated (tag: {', '.join(matched[:5])})",
                )
            ]
        return []

    if kind == _PRIORITY:
        if not config.get("escalate_on_urgent"):
            return []
        current = str(event.get("current") or "").upper()
        previous = str(event.get("previous") or "").upper()
        if current == "URGENT" and previous != "URGENT":
            return [
                base.Signal(
                    base.REVERSAL,
                    occasion,
                    at,
                    event_id,
                    note=f"escalated (priority {previous or '?'} -> URGENT)",
                )
            ]
        return []

    rating = event.get("satisfaction_score")
    score = str(rating.get("score") if isinstance(rating, dict) else "").upper()
    if score == "BAD":
        return [base.Signal(base.FAILURE, occasion, at, event_id, note="CSAT BAD")]
    return []
