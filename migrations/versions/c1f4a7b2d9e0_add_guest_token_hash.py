"""add guest_token_hash to tryon_sessions

Revision ID: c1f4a7b2d9e0
Revises: 856bdd8ff182
Create Date: 2026-11-26 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1f4a7b2d9e0'
down_revision: Union[str, Sequence[str], None] = '856bdd8ff182'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable guest_token_hash column (NULL for registered-user sessions)."""
    op.add_column(
        'tryon_sessions',
        sa.Column('guest_token_hash', sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    """Remove the guest_token_hash column."""
    op.drop_column('tryon_sessions', 'guest_token_hash')