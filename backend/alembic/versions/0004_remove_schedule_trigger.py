"""Remove the Schedule Trigger: drop workflow_schedules and schedule_occurrences

The Schedule Trigger was removed from the product. Saved workflows that still contain a
``core.schedule_trigger`` node are reported by the planner (see ``app.registry.legacy``); their
definitions are untouched. Dropping a table also drops its RLS setting on PostgreSQL. Downgrade
recreates both tables (empty) with the 0002 shape and re-enables RLS like 0003.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("schedule_occurrences", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_schedule_occurrences_schedule_id"))
    op.drop_table("schedule_occurrences")

    with op.batch_alter_table("workflow_schedules", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_workflow_schedules_workflow_id"))
        batch_op.drop_index(batch_op.f("ix_workflow_schedules_user_id"))
        batch_op.drop_index(batch_op.f("ix_workflow_schedules_next_run_at"))
    op.drop_table("workflow_schedules")


def downgrade() -> None:
    op.create_table(
        "workflow_schedules",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("node_id", sa.String(length=255), nullable=False),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_execution_id", sa.String(length=64), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "node_id", name="uq_workflow_schedule_node"),
    )
    with op.batch_alter_table("workflow_schedules", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_workflow_schedules_next_run_at"), ["next_run_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_workflow_schedules_user_id"), ["user_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_workflow_schedules_workflow_id"), ["workflow_id"], unique=False)

    op.create_table(
        "schedule_occurrences",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("schedule_id", sa.String(length=64), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("execution_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["schedule_id"], ["workflow_schedules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("schedule_id", "scheduled_for", name="uq_schedule_occurrence"),
    )
    with op.batch_alter_table("schedule_occurrences", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_schedule_occurrences_schedule_id"), ["schedule_id"], unique=False)

    if op.get_context().dialect.name == "postgresql":
        for table in ("workflow_schedules", "schedule_occurrences"):
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
