"""Transactional causal-evidence invalidation without scanning observations."""

from __future__ import annotations

from typing import Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "aa17f3c9d642"
down_revision: Union[str, None] = "b7f42d1c9a55"
branch_labels = None
depends_on = None

_TABLES = ("holdout_evidence_revisions",)

_OPERATOR = "current_setting('app.operator_scope', true) = 'all_orgs'"
_OWN_ROWS = "org_id::text = current_setting('app.org_id', true)"
_POLICY = f"{_OWN_ROWS} OR {_OPERATOR}"

TRIGGER_DDL = (
    """
    CREATE OR REPLACE FUNCTION holdout_evidence_bump_insert() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    BEGIN
        INSERT INTO holdout_evidence_revisions(org_id, salt, revision)
        SELECT inserted.org_id, inserted.salt, 1
        FROM (SELECT DISTINCT org_id, salt FROM new_rows) AS inserted
        GROUP BY inserted.org_id, inserted.salt
        ON CONFLICT (org_id, salt) DO UPDATE
        SET revision = holdout_evidence_revisions.revision + 1
        WHERE EXISTS (
            SELECT 1 FROM new_rows
            WHERE new_rows.org_id = excluded.org_id
              AND new_rows.salt = excluded.salt
              AND (new_rows.succeeded IS NOT NULL OR new_rows.resolved_at IS NOT NULL)
        );
        RETURN NULL;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION holdout_evidence_bump_update() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    BEGIN
        INSERT INTO holdout_evidence_revisions(org_id, salt, revision)
        SELECT org_id, salt, 1
        FROM (
            SELECT org_id, salt FROM new_rows
            UNION
            SELECT org_id, salt FROM old_rows
        ) AS changed
        ON CONFLICT (org_id, salt) DO UPDATE
        SET revision = holdout_evidence_revisions.revision + 1;
        RETURN NULL;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION holdout_evidence_bump_delete() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    BEGIN
        INSERT INTO holdout_evidence_revisions(org_id, salt, revision)
        SELECT org_id, salt, 1 FROM (SELECT DISTINCT org_id, salt FROM old_rows) AS changed
        ON CONFLICT (org_id, salt) DO UPDATE
        SET revision = holdout_evidence_revisions.revision + 1;
        RETURN NULL;
    END
    $$
    """,
    """
    CREATE TRIGGER holdout_evidence_insert
    AFTER INSERT ON holdout_observations
    REFERENCING NEW TABLE AS new_rows
    FOR EACH STATEMENT EXECUTE FUNCTION holdout_evidence_bump_insert()
    """,
    """
    CREATE TRIGGER holdout_evidence_update
    AFTER UPDATE ON holdout_observations
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT EXECUTE FUNCTION holdout_evidence_bump_update()
    """,
    """
    CREATE TRIGGER holdout_evidence_delete
    AFTER DELETE ON holdout_observations
    REFERENCING OLD TABLE AS old_rows
    FOR EACH STATEMENT EXECUTE FUNCTION holdout_evidence_bump_delete()
    """,
)


def upgrade() -> None:
    op.execute("LOCK TABLE holdout_observations IN SHARE ROW EXCLUSIVE MODE")
    op.create_table(
        "holdout_evidence_revisions",
        sa.Column(
            "org_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        ),
        sa.Column("salt", sa.String(64), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("org_id", "salt"),
        sa.CheckConstraint("revision >= 0", name="ck_holdout_evidence_revision"),
    )
    op.execute(
        """
        INSERT INTO holdout_evidence_revisions(org_id, salt, revision)
        SELECT org_id, salt, 1 FROM holdout_observations GROUP BY org_id, salt
        """
    )
    for statement in TRIGGER_DDL:
        op.execute(statement)
    op.execute("ALTER TABLE holdout_evidence_revisions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE holdout_evidence_revisions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY org_isolation ON holdout_evidence_revisions FOR ALL "
        "USING (" + _POLICY + ") WITH CHECK (" + _POLICY + ")"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS holdout_evidence_insert ON holdout_observations")
    op.execute("DROP TRIGGER IF EXISTS holdout_evidence_update ON holdout_observations")
    op.execute("DROP TRIGGER IF EXISTS holdout_evidence_delete ON holdout_observations")
    op.execute("DROP FUNCTION IF EXISTS holdout_evidence_bump_insert()")
    op.execute("DROP FUNCTION IF EXISTS holdout_evidence_bump_update()")
    op.execute("DROP FUNCTION IF EXISTS holdout_evidence_bump_delete()")
    op.drop_table("holdout_evidence_revisions")
