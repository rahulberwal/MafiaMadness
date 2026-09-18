from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.game import Game
    from app.models.game_player import GamePlayer


class VoteStage(str, Enum):
    TOP_GROUP = "TOP_GROUP"
    FINAL = "FINAL"
    TIE_BREAK = "TIE_BREAK"


class GameVote(Base):
    __tablename__ = "game_votes"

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
        back_populates="votes",
    )

    round_number: Mapped[int] = mapped_column(
        nullable=False,
        index=True,
    )

    stage: Mapped[VoteStage] = mapped_column(
        SQLEnum(VoteStage),
        nullable=False,
    )

    voter_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=False,
        index=True,
    )

    target_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=False,
        index=True,
    )

    voter: Mapped["GamePlayer"] = relationship(
        "GamePlayer",
        foreign_keys=[voter_id],
    )

    target: Mapped["GamePlayer"] = relationship(
        "GamePlayer",
        foreign_keys=[target_id],
    )

    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )