from unittest.mock import MagicMock

import pytest

from app.services.god_authorization_service import (
    GodAuthorizationService,
    GodAuthorizationServiceError,
)
from app.services.god_session_service import GodSessionServiceError


def make_god_session(
    *,
    game_id: str = "game-1",
    active: bool = True,
):
    god_session = MagicMock()
    god_session.game_id = game_id
    god_session.active = active
    return god_session


def make_service(
    *,
    god_session=None,
    authenticate_error=None,
):
    db = MagicMock()
    service = GodAuthorizationService(db)

    service.god_session_service = MagicMock()

    if authenticate_error is not None:
        service.god_session_service.authenticate.side_effect = (
            authenticate_error
        )
    else:
        service.god_session_service.authenticate.return_value = (
            god_session
        )

    return service


def test_authorize_returns_session_for_matching_game():
    god_session = make_god_session(
        game_id="game-1",
    )

    service = make_service(
        god_session=god_session,
    )

    result = service.authorize(
        god_token="valid-token",
        game_id="game-1",
    )

    assert result is god_session

    service.god_session_service.authenticate.assert_called_once_with(
        "valid-token",
    )


def test_authorize_rejects_wrong_game():
    god_session = make_god_session(
        game_id="game-1",
    )

    service = make_service(
        god_session=god_session,
    )

    with pytest.raises(
        GodAuthorizationServiceError,
        match="not authorized for this game",
    ):
        service.authorize(
            god_token="valid-token",
            game_id="game-2",
        )

    service.god_session_service.authenticate.assert_called_once_with(
        "valid-token",
    )


def test_authorize_translates_invalid_token_error():
    service = make_service(
        authenticate_error=GodSessionServiceError(
            "Invalid God token.",
        ),
    )

    with pytest.raises(
        GodAuthorizationServiceError,
        match="Invalid God token",
    ):
        service.authorize(
            god_token="invalid-token",
            game_id="game-1",
        )

    service.god_session_service.authenticate.assert_called_once_with(
        "invalid-token",
    )


def test_authorize_translates_inactive_session_error():
    service = make_service(
        authenticate_error=GodSessionServiceError(
            "God session is no longer active.",
        ),
    )

    with pytest.raises(
        GodAuthorizationServiceError,
        match="no longer active",
    ):
        service.authorize(
            god_token="revoked-token",
            game_id="game-1",
        )


def test_authorize_does_not_modify_session():
    god_session = make_god_session(
        game_id="game-1",
    )

    service = make_service(
        god_session=god_session,
    )

    service.authorize(
        god_token="valid-token",
        game_id="game-1",
    )

    assert god_session.game_id == "game-1"
    assert god_session.active is True