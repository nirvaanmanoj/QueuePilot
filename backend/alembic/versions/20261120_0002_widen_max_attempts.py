"""widen jobs.max_attempts limit from 50 to 1000

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-20

Manual retries of dead-lettered jobs grant extra attempts
(max_attempts = attempts + N). The attempt counter keeps growing across manual
retries (attempt numbers stay unique in job_attempts), so the old cap of 50
could block a legitimate retry. The API still caps *new* jobs at 50.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_jobs_max_attempts_range"), "jobs", type_="check")
    op.create_check_constraint(op.f("ck_jobs_max_attempts_range"), "jobs", "max_attempts BETWEEN 1 AND 1000")


def downgrade() -> None:
    # Clamp first so the stricter constraint can be re-added.
    op.execute("UPDATE jobs SET max_attempts = 50 WHERE max_attempts > 50")
    op.drop_constraint(op.f("ck_jobs_max_attempts_range"), "jobs", type_="check")
    op.create_check_constraint(op.f("ck_jobs_max_attempts_range"), "jobs", "max_attempts BETWEEN 1 AND 50")
