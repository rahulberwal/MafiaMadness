from __future__ import annotations

from app.models.god_session import GodSession
from app.services.god_session_service import (
    GodSessionService,
    GodSessionServiceError,
)


class GodAuthorizationServiceError(Exception):
    """Raised when a God authorization check fails."""


class GodAuthorizationService:
    """
    Service responsible for authorizing God operations for a specific game.

    Authentication is delegated to GodSessionService.

    This service verifies that:
    - the God token is valid
    - the God session is active
    - the authenticated God session belongs to the requested game

    This service does not:
    - modify GamePlayer records
    - modify game state
    - perform God operations
    - commit or rollback transactions
    """

    def __init__(self, session) -> None:
        self.session = session
        self.god_session_service = GodSessionService(session)

    def authorize(
        self,
        god_token: str,
        game_id: str,
    ) -> GodSession:
        """
        Authenticate the God token and authorize it for one game.

        Returns the authenticated GodSession when authorization succeeds.
        """

        try:
            god_session = self.god_session_service.authenticate(
                god_token,
            )
        except GodSessionServiceError as exc:
            raise GodAuthorizationServiceError(
                str(exc),
            ) from exc

        if god_session.game_id != game_id:
            raise GodAuthorizationServiceError(
                "God session is not authorized for this game.",
            )

        return god_session