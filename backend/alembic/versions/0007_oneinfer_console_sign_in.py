"""OneInfer console sign-in: link a user to their OneInfer developer account

Adds users.oneinfer_developer_id (nullable, unique). Additive: older backends ignore the column.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("oneinfer_developer_id", sa.String(length=128), nullable=True))
        batch.create_index("ix_users_oneinfer_developer_id", ["oneinfer_developer_id"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_oneinfer_developer_id")
        batch.drop_column("oneinfer_developer_id")
