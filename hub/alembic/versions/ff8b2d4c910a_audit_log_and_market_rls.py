"""Enforce RLS on audit_log and require explicit operator scope on marketplace tables."""

from alembic import op

revision = "ff8b2d4c910a"
down_revision = "ff7adce4f618"
branch_labels = None
depends_on = None

OWN = "org_id::text = current_setting('app.org_id', true)"
OPERATOR = "current_setting('app.operator_scope', true) = 'all_orgs'"
LEGACY = "coalesce(current_setting('app.org_id', true), '') = ''"


def _policy(table: str, name: str, predicate: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
    op.execute(f"CREATE POLICY {name} ON {table} USING ({predicate}) WITH CHECK ({predicate})")


def upgrade() -> None:
    _policy("audit_log", "org_isolation", f"(org_id IS NOT NULL AND {OWN}) OR {OPERATOR}")
    for table in ("market_publishers", "market_listings"):
        _policy(table, "org_isolation", f"{OWN} OR {OPERATOR}")
    op.execute("ALTER TABLE memory_records ADD COLUMN IF NOT EXISTS forget_at TIMESTAMPTZ")
    op.execute(
        """
        UPDATE memory_records
        SET forget_at = (record -> 'payload' ->> 'forget_after')::timestamptz
        WHERE forget_at IS NULL
          AND (record -> 'payload' ->> 'forget_after') ~ '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])[T ]'
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_memory_records_record_gin ON memory_records USING gin (record)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_memory_records_forget_at "
        "ON memory_records (org_id, forget_at, id) WHERE forget_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_connector_deliveries_received_at ON connector_deliveries (received_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_processed_webhook_events_processed_at "
        "ON processed_webhook_events (processed_at)"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('hub_rate_limit_buckets') IS NOT NULL THEN
                CREATE INDEX IF NOT EXISTS ix_hub_rate_limit_buckets_limiter_refill
                    ON hub_rate_limit_buckets (limiter_name, last_refill);
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_hub_rate_limit_buckets_limiter_refill")
    op.execute("DROP INDEX IF EXISTS ix_processed_webhook_events_processed_at")
    op.execute("DROP INDEX IF EXISTS ix_connector_deliveries_received_at")
    op.execute("DROP INDEX IF EXISTS ix_memory_records_forget_at")
    op.execute("DROP INDEX IF EXISTS ix_memory_records_record_gin")
    op.execute("ALTER TABLE memory_records DROP COLUMN IF EXISTS forget_at")
    for table in ("market_publishers", "market_listings"):
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(
            f"CREATE POLICY org_isolation ON {table} "
            f"AS PERMISSIVE FOR ALL USING ({LEGACY} OR {OWN}) WITH CHECK ({LEGACY} OR {OWN})"
        )
    op.execute("DROP POLICY IF EXISTS org_isolation ON audit_log")
    op.execute("ALTER TABLE audit_log NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_log DISABLE ROW LEVEL SECURITY")
