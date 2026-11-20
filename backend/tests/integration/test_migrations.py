"""Migrations can be applied, rolled back and re-applied cleanly."""

from __future__ import annotations

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.config import Settings
from app.models import Base
from tests.integration.conftest import alembic_config

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {"jobs", "job_attempts", "job_events", "processed_documents"}


def _enum_types(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(text("SELECT typname FROM pg_type WHERE typtype = 'e'")).scalars())


def test_downgrade_removes_everything_and_upgrade_restores_it(
    engine: Engine, settings: Settings
) -> None:
    cfg = alembic_config(settings.database_url)

    command.downgrade(cfg, "base")
    assert EXPECTED_TABLES.isdisjoint(inspect(engine).get_table_names())
    assert {"job_status", "attempt_outcome"}.isdisjoint(_enum_types(engine))

    command.upgrade(cfg, "head")
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())
    assert {"job_status", "attempt_outcome"} <= _enum_types(engine)


def test_models_and_migrations_agree(engine: Engine) -> None:
    """If someone edits models.py without a migration, this fails."""
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
