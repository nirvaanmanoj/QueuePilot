"""task assignment: jobs.role and jobs.assigned_worker

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-25

Both NULL means "anyone may take it", so existing jobs keep working unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("role", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("assigned_worker", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_jobs_single_assignment"), "jobs", "role IS NULL OR assigned_worker IS NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_jobs_single_assignment"), "jobs", type_="check")
    op.drop_column("jobs", "assigned_worker")
    op.drop_column("jobs", "role")
