from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.engine.runtime_game_registry import RuntimeGameRegistry
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.models.player_session import PlayerSession


class RuntimeGameCleanupService:
    """Evict inactive games from the in-memory runtime registry.

    A browser disconnect alone never deletes the persisted game. Once every
    in-game player has been disconnected for the configured abandonment
    period, only the in-memory RuntimeGameState is evicted. The database row
    remains authoritative and can be rehydrated if the game is accessed again.
    """

    ABANDONMENT_GRACE_MINUTES = 10 * 60
    TERMINAL_RUNTIME_RETENTION_MINUTES = 10 * 60
    SWEEP_INTERVAL_SECONDS = 60

    _TERMINAL_STATUSES = {
        GameStatus.GAME_OVER,
        GameStatus.CANCELLED,
    }

    def __init__(
        self,
        session: Session,
        registry: RuntimeGameRegistry,
        abandonment_grace_minutes: int = ABANDONMENT_GRACE_MINUTES,
    ) -> None:
        if abandonment_grace_minutes <= 0:
            raise ValueError("Abandonment grace must be greater than zero minutes.")
        self.session = session
        self.registry = registry
        self.abandonment_grace = timedelta(minutes=abandonment_grace_minutes)

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _latest_disconnected_at(
        sessions: list[PlayerSession],
    ) -> datetime | None:
        disconnected_at = [
            session.disconnected_at
            for session in sessions
            if session.disconnected_at is not None
        ]
        return max(disconnected_at) if disconnected_at else None

    def _abandonment_deadline(
        self,
        game: Game,
        players: list[GamePlayer],
    ) -> datetime:
        """Return the time after which an all-disconnected game may be cancelled."""
        sessions = [session for player in players for session in player.sessions]
        latest_disconnected_at = self._latest_disconnected_at(sessions)

        if latest_disconnected_at is None:
            return game.created_at + self.abandonment_grace

        return latest_disconnected_at + self.abandonment_grace

    def cleanup(self, now: datetime | None = None) -> tuple[str, ...]:
        """Evict runtime state for games idle beyond the abandonment period.

        The persisted Game row is intentionally left unchanged. Runtime
        eviction is a memory-management operation, not a game cancellation.
        If an evicted game is accessed later, the API can rehydrate its
        RuntimeGameState from the database.
        """
        now = now or self._utc_now()
        cleaned: list[str] = []

        games = self.session.query(Game).all()

        for game in games:
            if game.status in self._TERMINAL_STATUSES:
                if (
                    game.ended_at is not None
                    and now >= game.ended_at + timedelta(
                        minutes=self.TERMINAL_RUNTIME_RETENTION_MINUTES
                    )
                    and self.registry.contains(game.id)
                ):
                    self.registry.remove(game.id)
                continue

            if not self.registry.contains(game.id):
                continue

            players = (
                self.session.query(GamePlayer)
                .filter(
                    GamePlayer.game_id == game.id,
                    GamePlayer.participant_type == "PLAYER",
                    GamePlayer.in_game.is_(True),
                )
                .all()
            )

            # No remaining normal players means there is no active runtime
            # owner. Evict memory only; keep the database game intact.
            if not players:
                self.registry.remove(game.id)
                cleaned.append(game.id)
                continue

            # Any currently connected player keeps the runtime state alive.
            if any(
                session.connected
                for player in players
                for session in player.sessions
            ):
                continue

            if now < self._abandonment_deadline(game, players):
                continue

            # IMPORTANT: do not mark the DB game CANCELLED here. This cleanup
            # is specifically for in-memory state. The DB remains the source
            # of truth and the state can be rehydrated on a later request.
            if self.registry.contains(game.id):
                self.registry.remove(game.id)
                cleaned.append(game.id)

        return tuple(cleaned)
