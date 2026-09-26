"""add participant type to game players

Revision ID: participant_type_01
Revises: 4a4c391fc08b
"""
from alembic import op
import sqlalchemy as sa

revision = "participant_type_01"
down_revision = "222ef3cf733a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "game_players",
        sa.Column("participant_type", sa.String(length=32), nullable=False, server_default="PLAYER"),
    )
    op.alter_column("game_players", "participant_type", server_default=None)


def downgrade() -> None:
    op.drop_column("game_players", "participant_type")
