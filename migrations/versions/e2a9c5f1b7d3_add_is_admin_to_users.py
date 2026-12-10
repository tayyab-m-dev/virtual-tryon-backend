"""add is_admin to users

Revision ID: e2a9c5f1b7d3
Revises: c1f4a7b2d9e0
Create Date: 2026-11-26 12:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2a9c5f1b7d3'
down_revision: Union[str, Sequence[str], None] = 'c1f4a7b2d9e0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add non-nullable is_admin column defaulting to false for all users."""
    op.add_column(
        'users',
        sa.Column(
            'is_admin',
            sa.Boolean(),
            nullable=False,
            server_default=sa.text('false'),
        ),
    )


def downgrade() -> None:
    """Remove the is_admin column."""
    op.drop_column('users', 'is_admin')