"""Writing audit-log entries (hub/models.py: AuditLogEntry)."""

from __future__ import annotations

import hashlib
import unicodedata

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from hub.models import AuditLogEntry

ACTOR_OPERATOR_CLI = "operator-cli"

_MAX_SUMMARY = 500


def strip_unprintable(text: str) -> str:
    """Drop control and format characters from text destined for audit storage.

    Audit summaries are single-line strings rendered into operator terminals
    (`manage audit-log`), the console and SIEM exports. Unicode control (Cc)
    and format (Cf) characters never belong in one: a newline lets the writer
    of a summary forge surrounding entries in a terminal view, an ANSI escape
    manipulates that terminal outright, and bidi/zero-width format characters
    make one entry display as another (Trojan Source). The write boundary and
    the terminal renderer both apply this so legacy rows are safe too.
    """
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))


def safe_summary(action: str, summary: str) -> str:
    """Scrub credentials (and PII when policy enabled) from audit summaries."""
    if action in {"webhook.add", "webhook.disable"}:
        return "Webhook destination redacted"
    if not summary:
        return summary
    from unimem import memory_guard

    clean, _ = memory_guard.redact_secrets(summary)
    if memory_guard.privacy_redaction_enabled():
        clean, _ = memory_guard.redact_pii(clean)
    return strip_unprintable(clean)


def actor_for_api_key(key_prefix: str) -> str:
    """Build an `actor` string from an API key's non-secret prefix."""
    return f"api-key:{key_prefix}"


async def record(
    session: AsyncSession,
    *,
    actor: str,
    action: str,
    org_id: str | None = None,
    target_type: str = "",
    target_id: str = "",
    summary: str = "",
    append_transparency: bool = True,
) -> AuditLogEntry:
    summary = safe_summary(action, summary)
    entry = AuditLogEntry(
        actor=actor[:128],
        action=action[:64],
        org_id=org_id,
        target_type=target_type[:32],
        target_id=str(target_id)[:64],
        summary=summary[:_MAX_SUMMARY],
    )
    info = session.info if isinstance(session.info, dict) else {}
    key = info.get("transparency_key")
    if append_transparency and org_id and isinstance(key, str) and key:
        from hub import transparency

        previous = await session.scalar(text("SELECT current_setting('app.org_id', true)"))
        if previous and previous != str(org_id):
            raise PermissionError("audit organization does not match the bound tenant")
        # Signup and operator sessions may be unscoped. Transparency tables
        # require a tenant even there. A savepoint restores SET LOCAL on error
        # and keeps the audit row atomic with its signed transparency entry.
        async with session.begin_nested():
            await session.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(org_id)})
            session.add(entry)
            await transparency.append(
                session,
                org_id,
                {
                    "actor": actor[:128],
                    "action": action[:64],
                    "target_type": target_type[:32],
                    "target_id": str(target_id)[:64],
                    "summary_hash": hashlib.sha256(summary.encode()).hexdigest(),
                },
                secret=key,
                algorithm=info.get("transparency_algorithm", "hmac-sha256"),
            )
            await session.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": previous or ""})
    else:
        session.add(entry)
    return entry


class audit_context:
    """Async context manager that records an audit entry on completion with timing."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        actor: str,
        action: str,
        org_id: str | None = None,
        target_type: str = "",
        target_id: str = "",
    ) -> None:
        self.session = session
        self.actor = actor
        self.action = action
        self.org_id = org_id
        self.target_type = target_type
        self.target_id = target_id
        self.summary = ""

    async def __aenter__(self) -> audit_context:
        import time

        self.start_time = time.monotonic()
        return self

    async def __aexit__(self, exc_type, _exc_val, _exc_tb) -> None:
        import time

        duration_ms = round((time.monotonic() - self.start_time) * 1000)
        status = "failed" if exc_type else "ok"
        full_summary = f"[{status}] {self.summary or self.action} ({duration_ms}ms)"
        await record(
            self.session,
            actor=self.actor,
            action=self.action,
            org_id=self.org_id,
            target_type=self.target_type,
            target_id=self.target_id,
            summary=full_summary,
        )
