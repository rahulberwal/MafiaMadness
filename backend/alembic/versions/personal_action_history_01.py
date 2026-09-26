"""add persistent personal action history

Revision ID: personal_action_history_01
Revises: runtime_state_snapshot_01
"""
from alembic import op
import sqlalchemy as sa

revision = "personal_action_history_01"
down_revision = "runtime_state_snapshot_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "game_players",
        sa.Column("action_history", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("game_players", "action_history")
