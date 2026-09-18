"""add game vote player relationships

Revision ID: 9e6b32863715
Revises: 9f7a6c103b7b
Create Date: 2026-09-18

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "9e6b32863715"
down_revision: Union[str, Sequence[str], None] = "9f7a6c103b7b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_foreign_key(
        "fk_game_vote_voter",
        "game_votes",
        "game_players",
        ["voter_id"],
        ["id"],
    )

    op.create_foreign_key(
        "fk_game_vote_target",
        "game_votes",
        "game_players",
        ["target_id"],
        ["id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_game_vote_target",
        "game_votes",
        type_="foreignkey",
    )

    op.drop_constraint(
        "fk_game_vote_voter",
        "game_votes",
        type_="foreignkey",
    )