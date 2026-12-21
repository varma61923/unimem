"""Monotonic ordering for the durable webhook outbox."""

from __future__ import annotations

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7f42d1c9a55"
down_revision: Union[str, None] = "a6c31d9e8b42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "webhook_deliveries",
        sa.Column("sequence", sa.BigInteger(), sa.Identity(), nullable=False),
    )
    op.create_unique_constraint(
        "uq_webhook_deliveries_sequence",
        "webhook_deliveries",
        ["sequence"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_webhook_deliveries_sequence", "webhook_deliveries", type_="unique")
    op.drop_column("webhook_deliveries", "sequence")
