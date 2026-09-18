"""initial schema baseline

Revision ID: 20664d721691
Revises: 
Create Date: 2026-09-17 19:10:41.227902

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '20664d721691'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


game_status = postgresql.ENUM(
    "LOBBY",
    "ROLE_ASSIGNMENT",
    "DAY",
    "NIGHT",
    "MORNING",
    "VICTORY_CHECK",
    "PAUSED",
    "GAME_OVER",
    "CANCELLED",
    name="gamestatus",
    create_type=False,
)

action_status = postgresql.ENUM(
    "NOT_SUBMITTED",
    "SUBMITTED",
    "LOCKED",
    "INVALID",
    "RESOLVED",
    "NO_EFFECT",
    name="actionstatus",
    create_type=False,
)

vote_stage = postgresql.ENUM(
    "TOP_GROUP",
    "FINAL",
    "TIE_BREAK",
    name="votestage",
    create_type=False,
)

mafia_vote_stage = postgresql.ENUM(
    "PRIMARY",
    "TIE_BREAK",
    name="mafiavotestage",
    create_type=False,
)


def upgrade() -> None:
    """Create base tables and objects preceding later relationships."""
    bind = op.get_bind()

    game_status.create(bind, checkfirst=False)
    action_status.create(bind, checkfirst=False)
    vote_stage.create(bind, checkfirst=False)
    mafia_vote_stage.create(bind, checkfirst=False)

    op.create_table(
        "games",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("room_code", sa.String(length=12), nullable=False),
        sa.Column("status", game_status, nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("ruleset_version", sa.String(length=32), nullable=False),
        sa.Column("role_config_version", sa.String(length=32), nullable=False),
        sa.Column("mode_version", sa.String(length=32), nullable=False),
        sa.Column("max_players", sa.Integer(), nullable=False),
        sa.Column("god_player_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_games_room_code",
        "games",
        ["room_code"],
        unique=True,
    )

    op.create_table(
        "game_players",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("seat", sa.Integer(), nullable=False),
        sa.Column("alive", sa.Boolean(), nullable=False),
        sa.Column("in_game", sa.Boolean(), nullable=False),
        sa.Column("original_role", sa.String(length=64), nullable=True),
        sa.Column("current_role", sa.String(length=64), nullable=True),
        sa.Column("original_alignment", sa.String(length=32), nullable=True),
        sa.Column("current_alignment", sa.String(length=32), nullable=True),
        sa.Column("team", sa.String(length=32), nullable=True),
        sa.Column("statuses", sa.JSON(), nullable=True),
        sa.Column("powers", sa.JSON(), nullable=True),
        sa.Column("role_history", sa.JSON(), nullable=True),
        sa.Column("death_info", sa.JSON(), nullable=True),
        sa.Column("connection_state", sa.String(length=32), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_game_players_game_id",
        "game_players",
        ["game_id"],
        unique=False,
    )

    op.create_table(
        "player_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_player_id", sa.String(length=36), nullable=False),
        sa.Column(
            "reconnect_token_hash",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("connected", sa.Boolean(), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "disconnected_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "reconnect_deadline",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_player_sessions_game_player_id",
        "player_sessions",
        ["game_player_id"],
        unique=False,
    )
    op.create_index(
        "ix_player_sessions_reconnect_token_hash",
        "player_sessions",
        ["reconnect_token_hash"],
        unique=True,
    )

    op.create_table(
        "game_actions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=False),
        sa.Column("power_id", sa.String(length=64), nullable=False),
        sa.Column("target_ids", sa.JSON(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", action_status, nullable=False),
        sa.Column("resolution_id", sa.String(length=36), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_game_actions_game_id",
        "game_actions",
        ["game_id"],
        unique=False,
    )
    op.create_index(
        "ix_game_actions_actor_id",
        "game_actions",
        ["actor_id"],
        unique=False,
    )
    op.create_index(
        "ix_game_actions_resolution_id",
        "game_actions",
        ["resolution_id"],
        unique=False,
    )

    op.create_table(
        "game_votes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("stage", vote_stage, nullable=False),
        sa.Column("voter_id", sa.String(length=36), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_game_votes_game_id", "game_votes", ["game_id"])
    op.create_index(
        "ix_game_votes_round_number",
        "game_votes",
        ["round_number"],
    )
    op.create_index("ix_game_votes_voter_id", "game_votes", ["voter_id"])
    op.create_index("ix_game_votes_target_id", "game_votes", ["target_id"])

    op.create_table(
        "mafia_votes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("stage", mafia_vote_stage, nullable=False),
        sa.Column("voter_id", sa.String(length=36), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("modified_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mafia_votes_game_id", "mafia_votes", ["game_id"])
    op.create_index(
        "ix_mafia_votes_round_number",
        "mafia_votes",
        ["round_number"],
    )
    op.create_index("ix_mafia_votes_voter_id", "mafia_votes", ["voter_id"])
    op.create_index("ix_mafia_votes_target_id", "mafia_votes", ["target_id"])

    op.create_table(
        "game_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("target_id", sa.String(length=36), nullable=True),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_game_events_game_id", "game_events", ["game_id"])
    op.create_index("ix_game_events_event_type", "game_events", ["event_type"])
    op.create_index("ix_game_events_created_at", "game_events", ["created_at"])


def downgrade() -> None:
    """Drop the base schema after later revisions remove relationships."""
    op.drop_table("game_events")
    op.drop_table("mafia_votes")
    op.drop_table("game_votes")
    op.drop_table("game_actions")
    op.drop_table("player_sessions")
    op.drop_table("game_players")
    op.drop_table("games")

    bind = op.get_bind()
    mafia_vote_stage.drop(bind, checkfirst=False)
    vote_stage.drop(bind, checkfirst=False)
    action_status.drop(bind, checkfirst=False)
    game_status.drop(bind, checkfirst=False)
