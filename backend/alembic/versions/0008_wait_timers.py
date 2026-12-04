"""Wait node: wait_timers table

One row per Wait node that paused its execution. The execution is ``paused`` and the node ``waiting`` until
``resume_at``; the timer loop then claims the row (pending -> fired) and resumes the same execution. Additive.
On PostgreSQL the table gets RLS enabled like the tables in 0003 (no policies: the Data API is denied).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tables created here that get RLS enabled on PostgreSQL (checked by tests/test_deployment.py).
RLS_TABLES = ("wait_timers",)


def upgrade() -> None:
    op.create_table(
        "wait_timers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("node_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("resume_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["execution_id"], ["executions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id", "node_id", name="uq_wait_timer_execution_node"),
    )
    with op.batch_alter_table("wait_timers", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_wait_timers_execution_id"), ["execution_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_wait_timers_resume_at"), ["resume_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_wait_timers_status"), ["status"], unique=False)
        batch_op.create_index(batch_op.f("ix_wait_timers_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_wait_timers_workflow_id"), ["workflow_id"], unique=False)
    if op.get_context().dialect.name == "postgresql":
        for table in RLS_TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    with op.batch_alter_table("wait_timers", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_wait_timers_workflow_id"))
        batch_op.drop_index(batch_op.f("ix_wait_timers_user_id"))
        batch_op.drop_index(batch_op.f("ix_wait_timers_status"))
        batch_op.drop_index(batch_op.f("ix_wait_timers_resume_at"))
        batch_op.drop_index(batch_op.f("ix_wait_timers_execution_id"))
    op.drop_table("wait_timers")
