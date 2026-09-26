"""persist runtime game state for restart recovery

Revision ID: runtime_state_snapshot_01
Revises: participant_type_01
"""
from alembic import op
import sqlalchemy as sa

revision = "runtime_state_snapshot_01"
down_revision = "participant_type_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "games",
        sa.Column("starting_core_players", sa.Integer(), nullable=True),
    )
    op.add_column(
        "games",
        sa.Column("paused_from", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "games",
        sa.Column("day_vote_state", sa.JSON(), nullable=True),
    )
    op.add_column(
        "games",
        sa.Column("runtime_metadata", sa.JSON(), nullable=True),
    )
    op.add_column(
        "game_players",
        sa.Column("player_metadata", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("game_players", "player_metadata")
    op.drop_column("games", "runtime_metadata")
    op.drop_column("games", "day_vote_state")
    op.drop_column("games", "paused_from")
    op.drop_column("games", "starting_core_players")