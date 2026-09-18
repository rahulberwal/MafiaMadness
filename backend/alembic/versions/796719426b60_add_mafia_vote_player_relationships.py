"""add mafia vote player relationships

Revision ID: 796719426b60
Revises: 9e6b32863715
Create Date: 2026-09-18

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "796719426b60"
down_revision: Union[str, Sequence[str], None] = "9e6b32863715"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_foreign_key(
        "fk_mafia_vote_voter",
        "mafia_votes",
        "game_players",
        ["voter_id"],
        ["id"],
    )

    op.create_foreign_key(
        "fk_mafia_vote_target",
        "mafia_votes",
        "game_players",
        ["target_id"],
        ["id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_mafia_vote_target",
        "mafia_votes",
        type_="foreignkey",
    )

    op.drop_constraint(
        "fk_mafia_vote_voter",
        "mafia_votes",
        type_="foreignkey",
    )