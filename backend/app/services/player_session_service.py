from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy.orm import Session

from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.models.player_session import PlayerSession


class PlayerSessionServiceError(Exception):
    """Raised when a player session operation cannot be completed."""


@dataclass(frozen=True)
class ReconnectResponse:
    game_id: str
    room_code: str
    player_id: str
    session_id: str
    display_name: str
    seat: int
    game_status: str


class PlayerSessionService:
    """
    Service responsible for player connection and reconnection state.

    This service does not:
    - assign roles
    - resolve game actions
    - change alive/dead state
    - remove players from games
    - commit or rollback database transactions
    """

    RECONNECTION_WINDOW_MINUTES = 10 * 60

    def __init__(
        self,
        session: Session,
        reconnection_window_minutes: int = RECONNECTION_WINDOW_MINUTES,
    ) -> None:
        if reconnection_window_minutes <= 0:
            raise PlayerSessionServiceError(
                "Reconnection window must be greater than zero minutes."
            )

        self.session = session
        self.reconnection_window = timedelta(
            minutes=reconnection_window_minutes,
        )

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _hash_token(reconnect_token: str) -> str:
        return sha256(
            reconnect_token.encode("utf-8"),
        ).hexdigest()

    def _get_session_by_token(
        self,
        reconnect_token: str,
    ) -> PlayerSession:
        token_hash = self._hash_token(reconnect_token)

        player_session = (
            self.session.query(PlayerSession)
            .filter(
                PlayerSession.reconnect_token_hash == token_hash,
            )
            .first()
        )

        if player_session is None:
            raise PlayerSessionServiceError(
                "Invalid reconnect token."
            )

        return player_session

    def disconnect(
        self,
        reconnect_token: str,
    ) -> PlayerSession:
        """
        Mark the player session as disconnected.

        The player remains alive and in-game. Disconnecting does not
        create a death or leave event.
        """

        player_session = self._get_session_by_token(
            reconnect_token,
        )

        if not player_session.connected:
            return player_session

        now = self._utc_now()

        player_session.connected = False
        player_session.disconnected_at = now
        player_session.reconnect_deadline = (
            now + self.reconnection_window
        )

        player = player_session.game_player

        if player.in_game:
            player.connection_state = "DISCONNECTED"

        return player_session

    def mark_all_active_sessions_disconnected_for_restart(self) -> int:
        """Invalidate stale socket connection state after a backend restart.

        A process restart destroys every Socket.IO connection, but the database
        cannot receive a disconnect callback for those sockets. Treating those
        rows as still connected would prevent abandoned-game cleanup forever.
        Reconnection remains possible through the normal reconnect window.
        """
        now = self._utc_now()
        deadline = now + self.reconnection_window
        sessions = (
            self.session.query(PlayerSession)
            .join(GamePlayer, GamePlayer.id == PlayerSession.game_player_id)
            .join(Game, Game.id == GamePlayer.game_id)
            .filter(
                PlayerSession.connected.is_(True),
                Game.status.not_in({GameStatus.GAME_OVER, GameStatus.CANCELLED}),
            )
            .all()
        )

        for player_session in sessions:
            player_session.connected = False
            player_session.disconnected_at = now
            player_session.reconnect_deadline = deadline
            if player_session.game_player.in_game:
                player_session.game_player.connection_state = "DISCONNECTED"

        return len(sessions)

    def reconnect(
        self,
        reconnect_token: str,
    ) -> ReconnectResponse:
        """
        Reconnect a player using the previously issued reconnect token.

        The same GamePlayer and seat are restored. No new player row,
        seat, role, or game state is created.
        """

        player_session = self._get_session_by_token(
            reconnect_token,
        )

        player = player_session.game_player
        game = player.game

        if player.participant_type == "BANNED":
            raise PlayerSessionServiceError(
                "Player is banned from the game."
            )

        if not player.in_game:
            raise PlayerSessionServiceError(
                "Player is no longer in the game."
            )

        if player_session.connected:
            raise PlayerSessionServiceError(
                "Player session is already connected."
            )

        now = self._utc_now()
        deadline = player_session.reconnect_deadline

        if deadline is None:
            raise PlayerSessionServiceError(
                "Reconnect window is not available for this session."
            )

        if now > deadline:
            raise PlayerSessionServiceError(
                "Reconnect window has expired."
            )

        player_session.connected = True
        player_session.connected_at = now
        player_session.disconnected_at = None
        player_session.reconnect_deadline = None
        player.connection_state = "CONNECTED"

        return ReconnectResponse(
            game_id=game.id,
            room_code=game.room_code,
            player_id=player.id,
            session_id=player_session.id,
            display_name=player.display_name,
            seat=player.seat,
            game_status=game.status.value,
        )

    def get_session(
        self,
        reconnect_token: str,
    ) -> PlayerSession:
        """Return the session associated with a reconnect token."""

        return self._get_session_by_token(
            reconnect_token,
        )