from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy import UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.game import Game
    from app.models.player_session import PlayerSession
    from app.models.action import GameAction


class GamePlayer(Base):
    __tablename__ = "game_players"

    __table_args__ = (
        UniqueConstraint(
            "game_id",
            "seat",
            name="uq_game_player_game_seat",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    game_id: Mapped[str] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    game: Mapped["Game"] = relationship(
        "Game",
        back_populates="players",
        foreign_keys="GamePlayer.game_id",
    )

    sessions: Mapped[list["PlayerSession"]] = relationship(
        "PlayerSession",
        back_populates="game_player",
        cascade="all, delete-orphan",
    )

    actions: Mapped[list["GameAction"]] = relationship(
        "GameAction",
        back_populates="actor",
        foreign_keys="GameAction.actor_id",
    )

    display_name: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    seat: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    alive: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    in_game: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    original_role: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    current_role: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    original_alignment: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    current_alignment: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    team: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    statuses: Mapped[list | dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    powers: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    role_history: Mapped[list | None] = mapped_column(
        JSON,
        nullable=True,
    )

    action_history: Mapped[list | None] = mapped_column(
        JSON,
        nullable=True,
    )

    death_info: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    participant_type: Mapped[str] = mapped_column(
        String(32),
        default="PLAYER",
        nullable=False,
    )

    player_metadata: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    connection_state: Mapped[str] = mapped_column(
        String(32),
        default="CONNECTED",
        nullable=False,
    )

    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    left_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )