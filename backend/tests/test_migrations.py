"""Alembic migrations create exactly the schema described by the ORM models."""

import tempfile
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db.models import Base
from app.db.session import run_migrations


def test_migrations_match_models():
    db = Path(tempfile.mkdtemp()) / "migrate.db"
    run_migrations(f"sqlite+aiosqlite:///{db.as_posix()}")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
        assert {"users", "workflows", "workflow_versions", "executions", "node_executions", "execution_logs",
                "credentials", "alembic_version"} <= tables
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == [], diff


def test_0009_marks_existing_console_users_as_enterprise():
    from alembic import command
    from sqlalchemy import text

    from app.db.session import _alembic_config

    db = Path(tempfile.mkdtemp()) / "issuers.db"
    url = f"sqlite+aiosqlite:///{db.as_posix()}"
    command.upgrade(_alembic_config(url), "0008")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, email, password_hash, oneinfer_developer_id, created_at) VALUES "
            "('usr_a', 'a@x.com', 'h', 'dev_a', CURRENT_TIMESTAMP), "
            "('usr_b', 'b@x.com', 'h', NULL, CURRENT_TIMESTAMP)"
        ))
    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT id, oneinfer_issuer FROM users")).all())
    engine.dispose()
    assert rows == {"usr_a": "enterprise", "usr_b": None}
