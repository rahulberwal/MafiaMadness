from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, JSON, String
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.game import Game
    from app.models.game_player import GamePlayer


class ActionStatus(str, Enum):
    NOT_SUBMITTED = "NOT_SUBMITTED"
    SUBMITTED = "SUBMITTED"
    LOCKED = "LOCKED"
    INVALID = "INVALID"
    RESOLVED = "RESOLVED"
    NO_EFFECT = "NO_EFFECT"


class GameAction(Base):
    __tablename__ = "game_actions"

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

    actor_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=False,
        index=True,
    )

    power_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    target_ids: Mapped[list | dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    modified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    status: Mapped[ActionStatus] = mapped_column(
        SQLEnum(ActionStatus),
        nullable=False,
        default=ActionStatus.NOT_SUBMITTED,
    )

    resolution_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )

    result: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    game: Mapped["Game"] = relationship(
        "Game",
        back_populates="actions",
        foreign_keys=[game_id],
    )

    actor: Mapped["GamePlayer"] = relationship(
        "GamePlayer",
        back_populates="actions",
        foreign_keys=[actor_id],
    )