"""OneInfer console sign-in from more than one console (each with its own OneInfer API and accounts)

- users.oneinfer_issuer: the OneInfer API (console) a linked account belongs to; existing links are "enterprise",
  the only console until now.
- A OneInfer account is unique per issuer (uq_users_oneinfer_account) instead of by developer id alone.
- Emails stay unique for email/password accounts (uq_users_password_email); console accounts from different
  consoles may share an email, since they are different people's accounts as far as AgentWorks can tell.

Rolling the code back onto this schema still works: older code reads the same columns, and only one console
(enterprise) can have signed in until the new code adds another.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-23
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PASSWORD_ACCOUNTS = sa.text("oneinfer_developer_id IS NULL")


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("oneinfer_issuer", sa.String(length=32), nullable=True))
    op.execute("UPDATE users SET oneinfer_issuer = 'enterprise' WHERE oneinfer_developer_id IS NOT NULL")
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_oneinfer_developer_id")
        batch.create_index("ix_users_oneinfer_developer_id", ["oneinfer_developer_id"], unique=False)
        batch.create_unique_constraint("uq_users_oneinfer_account", ["oneinfer_issuer", "oneinfer_developer_id"])
        batch.drop_index("ix_users_email")
        batch.create_index("ix_users_email", ["email"], unique=False)
        batch.create_index(
            "uq_users_password_email", ["email"], unique=True,
            postgresql_where=PASSWORD_ACCOUNTS, sqlite_where=PASSWORD_ACCOUNTS,
        )


def downgrade() -> None:
    # Fails if two consoles' accounts share a developer id or an email: remove one of them first.
    with op.batch_alter_table("users") as batch:
        batch.drop_index("uq_users_password_email")
        batch.drop_index("ix_users_email")
        batch.create_index("ix_users_email", ["email"], unique=True)
        batch.drop_constraint("uq_users_oneinfer_account", type_="unique")
        batch.drop_index("ix_users_oneinfer_developer_id")
        batch.create_index("ix_users_oneinfer_developer_id", ["oneinfer_developer_id"], unique=True)
        batch.drop_column("oneinfer_issuer")
