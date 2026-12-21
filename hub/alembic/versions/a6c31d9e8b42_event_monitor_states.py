"""event monitor transition state"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a6c31d9e8b42"
down_revision: Union[str, None] = "ff8b2d4c910a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OPERATOR = "current_setting('app.operator_scope', true) = 'all_orgs'"
_OWN_ROWS = "org_id::text = current_setting('app.org_id', true)"
_POLICY = f"{_OWN_ROWS} OR {_OPERATOR}"
_NEW_TABLES = ("event_monitor_states",)


def upgrade() -> None:
    op.create_table(
        "event_monitor_states",
        sa.Column(
            "org_id",
            sa.UUID(as_uuid=False),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("state_key", sa.String(160), primary_key=True),
        sa.Column("state_value", sa.String(64), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute("ALTER TABLE event_monitor_states ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE event_monitor_states FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY org_isolation ON event_monitor_states
            AS PERMISSIVE FOR ALL
            USING ({_POLICY})
            WITH CHECK ({_POLICY})
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS org_isolation ON event_monitor_states")
    op.execute("ALTER TABLE event_monitor_states DISABLE ROW LEVEL SECURITY")
    op.drop_table("event_monitor_states")
