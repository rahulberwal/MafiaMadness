"""add game event player relationships

Revision ID: df5e22352c33
Revises: 796719426b60
Create Date: 2026-09-18

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "df5e22352c33"
down_revision: Union[str, Sequence[str], None] = "796719426b60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index(
        "ix_game_events_actor_id",
        "game_events",
        ["actor_id"],
        unique=False,
    )

    op.create_index(
        "ix_game_events_target_id",
        "game_events",
        ["target_id"],
        unique=False,
    )

    op.create_foreign_key(
        "fk_game_event_actor",
        "game_events",
        "game_players",
        ["actor_id"],
        ["id"],
    )

    op.create_foreign_key(
        "fk_game_event_target",
        "game_events",
        "game_players",
        ["target_id"],
        ["id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_game_event_target",
        "game_events",
        type_="foreignkey",
    )

    op.drop_constraint(
        "fk_game_event_actor",
        "game_events",
        type_="foreignkey",
    )

    op.drop_index(
        "ix_game_events_target_id",
        table_name="game_events",
    )

    op.drop_index(
        "ix_game_events_actor_id",
        table_name="game_events",
    )