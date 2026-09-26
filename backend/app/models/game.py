from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from typing import TYPE_CHECKING

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.game_player import GamePlayer
    from app.models.event import GameEvent
    from app.models.action import GameAction
    from app.models.vote import GameVote
    from app.models.mafia_vote import MafiaVote


class GameStatus(str, Enum):
    LOBBY = "LOBBY"
    ROLE_ASSIGNMENT = "ROLE_ASSIGNMENT"
    DAY = "DAY"
    NIGHT = "NIGHT"
    MORNING = "MORNING"
    VICTORY_CHECK = "VICTORY_CHECK"
    PAUSED = "PAUSED"
    GAME_OVER = "GAME_OVER"
    CANCELLED = "CANCELLED"


class Game(Base):
    __tablename__ = "games"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4()),
    )

    room_code: Mapped[str] = mapped_column(
        String(12),
        unique=True,
        nullable=False,
        index=True,
    )

    status: Mapped[GameStatus] = mapped_column(
        SQLEnum(GameStatus),
        default=GameStatus.LOBBY,
        nullable=False,
    )

    round_number: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    ruleset_version: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    role_config_version: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    mode_version: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    max_players: Mapped[int] = mapped_column(
        Integer,
        default=40,
        nullable=False,
    )

    starting_core_players: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    paused_from: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    day_vote_state: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    runtime_metadata: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    god_player_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"),
        nullable=True,
    )

    god_player: Mapped["GamePlayer | None"] = relationship(
        "GamePlayer",
        foreign_keys=[god_player_id],
    )

    players: Mapped[list["GamePlayer"]] = relationship(
        "GamePlayer",
        back_populates="game",
        foreign_keys="GamePlayer.game_id",
        cascade="all, delete-orphan",
    )

    events: Mapped[list["GameEvent"]] = relationship(
        "GameEvent",
        back_populates="game",
        foreign_keys="GameEvent.game_id",
        cascade="all, delete-orphan",
    )

    actions: Mapped[list["GameAction"]] = relationship(
        "GameAction",
        back_populates="game",
        foreign_keys="GameAction.game_id",
        cascade="all, delete-orphan",
    )

    votes: Mapped[list["GameVote"]] = relationship(
        "GameVote",
        back_populates="game",
        foreign_keys="GameVote.game_id",
        cascade="all, delete-orphan",
    )

    mafia_votes: Mapped[list["MafiaVote"]] = relationship(
        "MafiaVote",
        back_populates="game",
        foreign_keys="MafiaVote.game_id",
        cascade="all, delete-orphan",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )