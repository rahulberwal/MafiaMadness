from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.services.god_session_service import (
    GodSessionService,
    GodSessionServiceError,
)


def make_game(
    *,
    game_id: str = "game-1",
):
    game = MagicMock()
    game.id = game_id
    return game


def make_god_session(
    *,
    session_id: str = "god-session-1",
    game_id: str = "game-1",
    token_hash: str = "hashed-token",
    active: bool = True,
):
    session = MagicMock()
    session.id = session_id
    session.game_id = game_id
    session.token_hash = token_hash
    session.active = active
    session.created_at = datetime.now(timezone.utc)
    session.revoked_at = None
    return session


def make_service(
    *,
    game=None,
    god_session=None,
):
    db = MagicMock()

    game_query = MagicMock()
    game_filter_result = MagicMock()
    game_filter_result.first.return_value = game
    game_query.filter.return_value = game_filter_result

    session_query = MagicMock()
    session_filter_result = MagicMock()
    session_filter_result.first.return_value = god_session
    session_query.filter.return_value = session_filter_result

    def query_side_effect(model):
        from app.models.game import Game
        from app.models.god_session import GodSession

        if model is Game:
            return game_query

        if model is GodSession:
            return session_query

        raise AssertionError(f"Unexpected model queried: {model}")

    db.query.side_effect = query_side_effect

    def flush_side_effect():
        created_session = db.add.call_args.args[0]

        if created_session.id is None:
            created_session.id = "god-session-generated"

    db.flush.side_effect = flush_side_effect

    service = GodSessionService(session=db)

    return service, db


def test_create_session_generates_token_and_persists_hash():
    game = make_game()

    service, db = make_service(
        game=game,
        god_session=None,
    )

    result = service.create_session("game-1")

    assert result.game_id == "game-1"
    assert result.session_id is not None
    assert isinstance(result.god_token, str)
    assert len(result.god_token) > 40

    db.add.assert_called_once()

    created_session = db.add.call_args.args[0]

    assert created_session.id == result.session_id
    assert created_session.game_id == "game-1"
    assert created_session.active is True
    assert created_session.token_hash == (
        service._hash_token(result.god_token)
    )
    assert created_session.token_hash != result.god_token

    db.flush.assert_called_once()
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_create_session_rejects_unknown_game():
    service, db = make_service(
        game=None,
        god_session=None,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="does not exist",
    ):
        service.create_session("unknown-game")

    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_create_session_rejects_existing_active_session():
    game = make_game()
    existing_session = make_god_session(active=True)

    service, db = make_service(
        game=game,
        god_session=existing_session,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="already exists",
    ):
        service.create_session("game-1")

    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_authenticate_returns_active_session():
    god_session = make_god_session(active=True)

    service, _ = make_service(
        god_session=god_session,
    )

    result = service.authenticate("test-token")

    assert result is god_session


def test_authenticate_rejects_invalid_token():
    service, _ = make_service(
        god_session=None,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="Invalid God token",
    ):
        service.authenticate("invalid-token")


def test_authenticate_rejects_inactive_session():
    god_session = make_god_session(active=False)

    service, _ = make_service(
        god_session=god_session,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="no longer active",
    ):
        service.authenticate("test-token")


def test_revoke_deactivates_session():
    god_session = make_god_session(active=True)

    service, db = make_service(
        god_session=god_session,
    )

    result = service.revoke("test-token")

    assert result is god_session
    assert god_session.active is False
    assert god_session.revoked_at is not None

    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_revoke_rejects_invalid_token():
    service, db = make_service(
        god_session=None,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="Invalid God token",
    ):
        service.revoke("invalid-token")

    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_get_session_returns_active_session():
    god_session = make_god_session(active=True)

    service, _ = make_service(
        god_session=god_session,
    )

    result = service.get_session("test-token")

    assert result is god_session


def test_get_session_rejects_inactive_session():
    god_session = make_god_session(active=False)

    service, _ = make_service(
        god_session=god_session,
    )

    with pytest.raises(
        GodSessionServiceError,
        match="no longer active",
    ):
        service.get_session("test-token")