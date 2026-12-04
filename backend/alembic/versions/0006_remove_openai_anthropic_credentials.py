"""Remove OpenAI and Anthropic: delete their stored API-key credentials

The OpenAI and Anthropic providers were removed; Gemini is the supported AI provider. Their encrypted
credentials can no longer be used, so they are deleted. Saved workflows are not modified: AI nodes that
still select an OpenAI/Anthropic model are reported by the planner ("choose a Gemini model").

Data-only and irreversible: downgrade cannot restore deleted secrets (it is a no-op).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-17
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REMOVED_TYPES = ("openai_api_key", "anthropic_api_key")


def upgrade() -> None:
    credentials = sa.table("credentials", sa.column("type", sa.String))
    op.execute(credentials.delete().where(credentials.c.type.in_(REMOVED_TYPES)))


def downgrade() -> None:
    # Deleted secrets cannot be restored.
    pass
