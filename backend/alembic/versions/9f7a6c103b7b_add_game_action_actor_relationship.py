"""add game action actor relationship

Revision ID: 9f7a6c103b7b
Revises: d33249544b0a
Create Date: 2026-09-18 09:05:28.489721

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "9f7a6c103b7b"
down_revision: Union[str, Sequence[str], None] = "d33249544b0a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_foreign_key(
        "fk_game_action_actor",
        "game_actions",
        "game_players",
        ["actor_id"],
        ["id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_game_action_actor",
        "game_actions",
        type_="foreignkey",
    )