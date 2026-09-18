from datetime import datetime, timezone
from uuid import uuid4
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.game import Game
    from app.models.game_player import GamePlayer


class GameEvent(Base):
    __tablename__ = "game_events"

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
        back_populates="events",
    )

    event_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )

    round_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    phase: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=True,
        index=True,
    )

    target_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=True,
        index=True,
    )

    actor: Mapped["GamePlayer | None"] = relationship(
        "GamePlayer",
        foreign_keys=[actor_id],
    )

    target: Mapped["GamePlayer | None"] = relationship(
        "GamePlayer",
        foreign_keys=[target_id],
    )

    data: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )