from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.models.game import GameStatus
from app.services.player_session_service import (
    PlayerSessionService,
    PlayerSessionServiceError,
)


def make_game_player(
    *,
    player_id: str = "player-1",
    display_name: str = "Player 1",
    seat: int = 1,
    in_game: bool = True,
    connection_state: str = "CONNECTED",
):
    player = MagicMock()
    player.id = player_id
    player.display_name = display_name
    player.seat = seat
    player.in_game = in_game
    player.connection_state = connection_state

    game = MagicMock()
    game.id = "game-1"
    game.room_code = "ABC123"
    game.status = GameStatus.LOBBY

    player.game = game

    return player


def make_player_session(
    *,
    session_id: str = "session-1",
    reconnect_token_hash: str = "hashed-token",
    connected: bool = True,
    player=None,
):
    session = MagicMock()
    session.id = session_id
    session.reconnect_token_hash = reconnect_token_hash
    session.connected = connected
    session.connected_at = datetime.now(timezone.utc)
    session.disconnected_at = None
    session.reconnect_deadline = None
    session.game_player = player or make_game_player()

    return session


def make_service(player_session):
    db = MagicMock()

    query = MagicMock()
    filter_result = MagicMock()
    filter_result.first.return_value = player_session

    query.filter.return_value = filter_result
    db.query.return_value = query

    service = PlayerSessionService(session=db)

    return service, db


def test_disconnect_marks_session_disconnected():
    player = make_game_player()
    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)

    result = service.disconnect("test-token")

    assert result is player_session
    assert player_session.connected is False
    assert player_session.disconnected_at is not None
    assert player_session.reconnect_deadline is not None
    assert player.connection_state == "DISCONNECTED"

    deadline_delta = (
        player_session.reconnect_deadline
        - player_session.disconnected_at
    )

    assert deadline_delta == timedelta(hours=10)


def test_disconnect_does_not_reset_existing_reconnect_window():
    player = make_game_player(connection_state="DISCONNECTED")
    player_session = make_player_session(
        connected=False,
        player=player,
    )
    original_disconnected_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    original_deadline = datetime.now(timezone.utc) + timedelta(minutes=4)
    player_session.disconnected_at = original_disconnected_at
    player_session.reconnect_deadline = original_deadline

    service, _ = make_service(player_session)

    result = service.disconnect("test-token")

    assert result is player_session
    assert player_session.connected is False
    assert player_session.disconnected_at is original_disconnected_at
    assert player_session.reconnect_deadline is original_deadline
    assert player.connection_state == "DISCONNECTED"


def test_disconnect_does_not_change_alive_or_in_game_state():
    player = make_game_player(in_game=True)
    player.alive = True

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)

    service.disconnect("test-token")

    assert player.alive is True
    assert player.in_game is True
    assert player.connection_state == "DISCONNECTED"


def test_disconnect_does_not_create_death_information():
    player = make_game_player()
    player.alive = True
    player.death_info = None

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)

    service.disconnect("test-token")

    assert player.alive is True
    assert player.death_info is None


def test_disconnect_does_not_change_removed_player_connection_state():
    player = make_game_player(
        in_game=False,
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)

    service.disconnect("test-token")

    assert player.in_game is False
    assert player.connection_state == "DISCONNECTED"


def test_reconnect_restores_same_player_and_session():
    player = make_game_player(
        player_id="player-123",
        display_name="Alice",
        seat=7,
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        session_id="session-123",
        connected=False,
        player=player,
    )

    disconnected_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    player_session.disconnected_at = disconnected_at
    player_session.reconnect_deadline = (
        datetime.now(timezone.utc) + timedelta(minutes=4)
    )

    service, _ = make_service(player_session)

    response = service.reconnect("test-token")

    assert response.game_id == "game-1"
    assert response.room_code == "ABC123"
    assert response.player_id == "player-123"
    assert response.session_id == "session-123"
    assert response.display_name == "Alice"
    assert response.seat == 7
    assert response.game_status == "LOBBY"

    assert player_session.connected is True
    assert player_session.disconnected_at is None
    assert player_session.reconnect_deadline is None
    assert player.connection_state == "CONNECTED"


def test_reconnect_does_not_create_new_player_or_session():
    player = make_game_player(
        player_id="original-player",
        seat=3,
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        session_id="original-session",
        connected=False,
        player=player,
    )

    player_session.reconnect_deadline = (
        datetime.now(timezone.utc) + timedelta(minutes=5)
    )

    service, db = make_service(player_session)

    response = service.reconnect("test-token")

    assert response.player_id == "original-player"
    assert response.session_id == "original-session"
    assert response.seat == 3

    db.add.assert_not_called()


def test_reconnect_with_invalid_token_is_rejected():
    db = MagicMock()

    query = MagicMock()
    filter_result = MagicMock()
    filter_result.first.return_value = None

    query.filter.return_value = filter_result
    db.query.return_value = query

    service = PlayerSessionService(session=db)

    with pytest.raises(
        PlayerSessionServiceError,
        match="Invalid reconnect token",
    ):
        service.reconnect("invalid-token")


def test_disconnect_with_invalid_token_is_rejected():
    db = MagicMock()

    query = MagicMock()
    filter_result = MagicMock()
    filter_result.first.return_value = None

    query.filter.return_value = filter_result
    db.query.return_value = query

    service = PlayerSessionService(session=db)

    with pytest.raises(
        PlayerSessionServiceError,
        match="Invalid reconnect token",
    ):
        service.disconnect("invalid-token")


def test_reconnect_rejects_already_connected_session():
    player = make_game_player()

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)

    with pytest.raises(
        PlayerSessionServiceError,
        match="already connected",
    ):
        service.reconnect("test-token")


def test_reconnect_rejects_player_no_longer_in_game():
    player = make_game_player(
        in_game=False,
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        connected=False,
        player=player,
    )

    player_session.reconnect_deadline = (
        datetime.now(timezone.utc) + timedelta(minutes=5)
    )

    service, _ = make_service(player_session)

    with pytest.raises(
        PlayerSessionServiceError,
        match="no longer in the game",
    ):
        service.reconnect("test-token")


def test_reconnect_rejects_missing_reconnect_deadline():
    player = make_game_player(
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        connected=False,
        player=player,
    )
    player_session.reconnect_deadline = None

    service, _ = make_service(player_session)

    with pytest.raises(
        PlayerSessionServiceError,
        match="Reconnect window is not available",
    ):
        service.reconnect("test-token")


def test_reconnect_rejects_expired_reconnect_window():
    player = make_game_player(
        connection_state="DISCONNECTED",
    )

    player_session = make_player_session(
        connected=False,
        player=player,
    )

    player_session.reconnect_deadline = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    )

    service, _ = make_service(player_session)

    with pytest.raises(
        PlayerSessionServiceError,
        match="Reconnect window has expired",
    ):
        service.reconnect("test-token")


def test_custom_reconnection_window_is_used():
    player = make_game_player()

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, _ = make_service(player_session)
    service.reconnection_window = timedelta(minutes=10)

    service.disconnect("test-token")

    deadline_delta = (
        player_session.reconnect_deadline
        - player_session.disconnected_at
    )

    assert deadline_delta == timedelta(minutes=10)


def test_service_does_not_commit_or_rollback():
    player = make_game_player()

    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, db = make_service(player_session)

    service.disconnect("test-token")

    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_get_session_returns_matching_session():
    player_session = make_player_session()

    service, _ = make_service(player_session)

    result = service.get_session("test-token")

    assert result is player_session

def test_restart_marks_active_sessions_disconnected_and_keeps_reconnect_window():
    player = make_game_player()
    player_session = make_player_session(
        connected=True,
        player=player,
    )

    service, db = make_service(player_session)
    query = db.query.return_value
    query.join.return_value = query
    query.filter.return_value = query
    query.all.return_value = [player_session]

    count = service.mark_all_active_sessions_disconnected_for_restart()

    assert count == 1
    assert player_session.connected is False
    assert player_session.disconnected_at is not None
    assert player_session.reconnect_deadline is not None
    assert player.connection_state == "DISCONNECTED"
    db.commit.assert_not_called()
