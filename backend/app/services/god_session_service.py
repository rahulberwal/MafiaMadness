from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy.orm import Session

from app.models.game import Game
from app.models.god_session import GodSession


class GodSessionServiceError(Exception):
    """Raised when a God session operation cannot be completed."""


@dataclass(frozen=True)
class GodSessionCreateResponse:
    game_id: str
    session_id: str
    god_token: str


class GodSessionService:
    """
    Service responsible for God authentication sessions.

    A God session is independent of GamePlayer and therefore does not
    consume a player seat.

    This service does not:
    - create or modify GamePlayer records
    - resolve game actions
    - authorize specific God operations
    - commit or rollback database transactions
    """

    TOKEN_BYTES = 32

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _hash_token(god_token: str) -> str:
        return sha256(
            god_token.encode("utf-8"),
        ).hexdigest()

    @staticmethod
    def _generate_token() -> str:
        return token_urlsafe(GodSessionService.TOKEN_BYTES)

    def create_session(
        self,
        game_id: str,
    ) -> GodSessionCreateResponse:
        """
        Create the God authentication session for one game.

        The plaintext token is returned exactly once to the caller.
        Only its SHA-256 hash is persisted.
        """

        game = (
            self.session.query(Game)
            .filter(Game.id == game_id)
            .first()
        )

        if game is None:
            raise GodSessionServiceError(
                f"Game '{game_id}' does not exist."
            )

        existing_active_session = (
            self.session.query(GodSession)
            .filter(
                GodSession.game_id == game_id,
                GodSession.active.is_(True),
            )
            .first()
        )

        if existing_active_session is not None:
            raise GodSessionServiceError(
                "An active God session already exists for this game."
            )

        god_token = self._generate_token()
        token_hash = self._hash_token(god_token)

        god_session = GodSession(
            game_id=game_id,
            token_hash=token_hash,
            active=True,
            created_at=self._utc_now(),
        )

        self.session.add(god_session)
        self.session.flush()

        return GodSessionCreateResponse(
            game_id=game_id,
            session_id=god_session.id,
            god_token=god_token,
        )

    def _get_session_by_token(
        self,
        god_token: str,
    ) -> GodSession:
        token_hash = self._hash_token(god_token)

        god_session = (
            self.session.query(GodSession)
            .filter(
                GodSession.token_hash == token_hash,
            )
            .first()
        )

        if god_session is None:
            raise GodSessionServiceError(
                "Invalid God token."
            )

        if not god_session.active:
            raise GodSessionServiceError(
                "God session is no longer active."
            )

        return god_session

    def authenticate(
        self,
        god_token: str,
    ) -> GodSession:
        """
        Authenticate a God token and return its active session.
        """

        return self._get_session_by_token(god_token)

    def revoke(
        self,
        god_token: str,
    ) -> GodSession:
        """
        Revoke an active God session.
        """

        god_session = self._get_session_by_token(god_token)

        god_session.active = False
        god_session.revoked_at = self._utc_now()

        return god_session

    def get_session(
        self,
        god_token: str,
    ) -> GodSession:
        """Return the active God session associated with a token."""

        return self._get_session_by_token(god_token)