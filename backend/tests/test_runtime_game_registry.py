import pytest

from app.engine.game_state import RuntimeGameState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.runtime_game_registry import (
    RuntimeGameRegistry,
    RuntimeGameRegistryError,
)


def make_state(
    game_id: str = "game-1",
) -> RuntimeGameState:
    return RuntimeGameState(
        game_id=game_id,
        room_code="ABC123",
        phase_state=PhaseState(
            phase=GamePhase.LOBBY,
            round_number=0,
        ),
        mode="normal",
        ruleset_version="1.0",
        role_config_version="1.0",
        mode_version="1.0",
        max_players=40,
    )


def test_register_and_get_returns_same_state() -> None:
    registry = RuntimeGameRegistry()
    state = make_state()

    registry.register(state)

    assert registry.get("game-1") is state


def test_contains_returns_true_for_registered_game() -> None:
    registry = RuntimeGameRegistry()
    state = make_state()

    registry.register(state)

    assert registry.contains("game-1") is True


def test_contains_returns_false_for_unknown_game() -> None:
    registry = RuntimeGameRegistry()

    assert registry.contains("missing-game") is False


def test_duplicate_game_registration_is_rejected() -> None:
    registry = RuntimeGameRegistry()

    registry.register(make_state())

    with pytest.raises(
        RuntimeGameRegistryError,
        match="already registered",
    ):
        registry.register(make_state())


def test_get_unknown_game_is_rejected() -> None:
    registry = RuntimeGameRegistry()

    with pytest.raises(
        RuntimeGameRegistryError,
        match="is not registered",
    ):
        registry.get("missing-game")


def test_remove_returns_and_removes_state() -> None:
    registry = RuntimeGameRegistry()
    state = make_state()

    registry.register(state)

    removed = registry.remove("game-1")

    assert removed is state
    assert registry.contains("game-1") is False


def test_remove_unknown_game_is_rejected() -> None:
    registry = RuntimeGameRegistry()

    with pytest.raises(
        RuntimeGameRegistryError,
        match="is not registered",
    ):
        registry.remove("missing-game")


def test_empty_game_id_is_rejected_by_get() -> None:
    registry = RuntimeGameRegistry()

    with pytest.raises(
        RuntimeGameRegistryError,
        match="Game ID is required",
    ):
        registry.get("")


def test_empty_game_id_is_rejected_by_remove() -> None:
    registry = RuntimeGameRegistry()

    with pytest.raises(
        RuntimeGameRegistryError,
        match="Game ID is required",
    ):
        registry.remove("")


def test_empty_game_id_is_false_for_contains() -> None:
    registry = RuntimeGameRegistry()

    assert registry.contains("") is False


def test_multiple_games_can_be_registered() -> None:
    registry = RuntimeGameRegistry()

    state_one = make_state("game-1")
    state_two = make_state("game-2")

    registry.register(state_one)
    registry.register(state_two)

    assert registry.get("game-1") is state_one
    assert registry.get("game-2") is state_two

def test_clear_removes_all_registered_states() -> None:
    registry = RuntimeGameRegistry()

    registry.register(make_state("game-1"))
    registry.register(make_state("game-2"))

    registry.clear()

    assert registry.contains("game-1") is False
    assert registry.contains("game-2") is False