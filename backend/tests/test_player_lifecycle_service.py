from datetime import datetime
from unittest.mock import MagicMock

import pytest

from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.services.player_lifecycle_service import (
    PlayerLifecycleService,
    PlayerLifecycleServiceError,
)


def make_state() -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="game-1",
        room_code="ABC123",
        phase_state=PhaseState(
            phase=GamePhase.DAY,
            round_number=1,
        ),
        mode="extended",
        ruleset_version="1.0.0",
        role_config_version="1.0.0",
        mode_version="1.0.0",
        max_players=40,
    )

    state.players["p1"] = RuntimePlayerState(
        player_id="p1",
        display_name="Alice",
        seat=1,
        alive=True,
        in_game=True,
        original_role="normal_villager",
        current_role="normal_villager",
        original_alignment="VILLAGER",
        current_alignment="VILLAGER",
        team="VILLAGER",
        death_info=None,
        connection_state="DISCONNECTED",
    )

    return state


def make_service() -> PlayerLifecycleService:
    service = PlayerLifecycleService(
        session=MagicMock(),
    )

    service.persistence = MagicMock()

    return service


def make_persisted_player() -> MagicMock:
    player = MagicMock()
    player.id = "p1"
    player.game_id = "game-1"
    player.display_name = "Alice"
    player.seat = 1
    player.alive = True
    player.in_game = True
    player.left_at = None

    return player


def configure_persisted_player(
    service: PlayerLifecycleService,
    player: MagicMock,
) -> None:
    query = MagicMock()
    query.filter.return_value.first.return_value = player

    service.session.query.return_value = query


def test_leave_player_removes_player_from_active_game():
    state = make_state()
    service = make_service()

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    response = service.leave_player(
        state=state,
        player_id="p1",
    )

    player = state.players["p1"]

    assert response.game_id == "game-1"
    assert response.player_id == "p1"
    assert response.display_name == "Alice"
    assert response.seat == 1
    assert response.in_game is False
    assert response.alive is False

    assert player.in_game is False
    assert player.alive is False


def test_leave_player_is_not_recorded_as_death():
    state = make_state()
    service = make_service()

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    service.leave_player(
        state=state,
        player_id="p1",
    )

    player = state.players["p1"]

    assert player.death_info is None

    service.persistence.record_player_left.assert_called_once_with(
        state=state,
        player_id="p1",
    )

    service.persistence.record_player_killed.assert_not_called()


def test_leave_player_preserves_identity_and_role_history():
    state = make_state()
    service = make_service()

    state.players["p1"].role_history = [
        {
            "role": "normal_villager",
            "round": 0,
        }
    ]

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    service.leave_player(
        state=state,
        player_id="p1",
    )

    player = state.players["p1"]

    assert player.player_id == "p1"
    assert player.display_name == "Alice"
    assert player.seat == 1
    assert player.original_role == "normal_villager"
    assert player.current_role == "normal_villager"
    assert player.role_history == [
        {
            "role": "normal_villager",
            "round": 0,
        }
    ]


def test_leave_player_persists_in_game_and_alive_as_false():
    state = make_state()
    service = make_service()

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    service.leave_player(
        state=state,
        player_id="p1",
    )

    assert persisted_player.in_game is False
    assert persisted_player.alive is False
    assert isinstance(
        persisted_player.left_at,
        datetime,
    )


def test_leave_player_records_left_event():
    state = make_state()
    service = make_service()

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    service.leave_player(
        state=state,
        player_id="p1",
    )

    service.persistence.record_player_left.assert_called_once()


def test_leave_player_rejects_unknown_player():
    state = make_state()
    service = make_service()

    with pytest.raises(
        PlayerLifecycleServiceError,
        match="Unknown player",
    ):
        service.leave_player(
            state=state,
            player_id="unknown",
        )

    service.persistence.record_player_left.assert_not_called()


def test_leave_player_rejects_player_already_removed():
    state = make_state()
    service = make_service()

    state.players["p1"].in_game = False
    state.players["p1"].alive = False

    with pytest.raises(
        PlayerLifecycleServiceError,
        match="already left",
    ):
        service.leave_player(
            state=state,
            player_id="p1",
        )

    service.persistence.record_player_left.assert_not_called()


def test_leave_player_rejects_missing_persisted_player():
    state = make_state()
    service = make_service()

    query = MagicMock()
    query.filter.return_value.first.return_value = None
    service.session.query.return_value = query

    with pytest.raises(
        PlayerLifecycleServiceError,
        match="does not exist",
    ):
        service.leave_player(
            state=state,
            player_id="p1",
        )

    assert state.players["p1"].in_game is True
    assert state.players["p1"].alive is True

    service.persistence.record_player_left.assert_not_called()


def test_leave_player_does_not_commit_or_rollback():
    state = make_state()
    service = make_service()

    persisted_player = make_persisted_player()
    configure_persisted_player(
        service,
        persisted_player,
    )

    service.leave_player(
        state=state,
        player_id="p1",
    )

    service.session.commit.assert_not_called()
    service.session.rollback.assert_not_called()