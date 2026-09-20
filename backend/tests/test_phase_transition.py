import pytest

from app.engine.phase_transition import (
    GamePhase,
    PhaseState,
    PhaseTransitionError,
    PhaseTransitionResolver,
)


def test_lobby_to_role_assignment():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.LOBBY, 0),
        GamePhase.ROLE_ASSIGNMENT,
    )

    assert result.previous_phase == GamePhase.LOBBY
    assert result.new_phase == GamePhase.ROLE_ASSIGNMENT
    assert result.previous_round_number == 0
    assert result.new_round_number == 0


def test_role_assignment_to_round_zero_day():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.ROLE_ASSIGNMENT, 0),
        GamePhase.DAY,
    )

    assert result.new_phase == GamePhase.DAY
    assert result.new_round_number == 0


def test_day_to_night_same_round():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.DAY, 0),
        GamePhase.NIGHT,
    )

    assert result.new_phase == GamePhase.NIGHT
    assert result.new_round_number == 0


def test_night_to_morning_same_round():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.NIGHT, 0),
        GamePhase.MORNING,
    )

    assert result.new_phase == GamePhase.MORNING
    assert result.new_round_number == 0


def test_morning_to_victory_check_same_round():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.MORNING, 0),
        GamePhase.VICTORY_CHECK,
    )

    assert result.new_phase == GamePhase.VICTORY_CHECK
    assert result.new_round_number == 0


def test_victory_check_to_next_day_advances_round():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.VICTORY_CHECK, 0),
        GamePhase.DAY,
        new_round_number=1,
    )

    assert result.new_phase == GamePhase.DAY
    assert result.previous_round_number == 0
    assert result.new_round_number == 1


def test_victory_check_to_game_over():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.VICTORY_CHECK, 5),
        GamePhase.GAME_OVER,
    )

    assert result.new_phase == GamePhase.GAME_OVER
    assert result.new_round_number == 5


def test_day_can_be_paused():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.DAY, 2),
        GamePhase.PAUSED,
    )

    assert result.new_phase == GamePhase.PAUSED
    assert result.new_round_number == 2
    assert result.paused_from == GamePhase.DAY


def test_paused_day_can_resume():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(
            GamePhase.PAUSED,
            2,
            paused_from=GamePhase.DAY,
        ),
        GamePhase.DAY,
    )

    assert result.new_phase == GamePhase.DAY
    assert result.new_round_number == 2
    assert result.paused_from is None


def test_night_can_be_paused_and_resumed():
    resolver = PhaseTransitionResolver()

    paused = resolver.resolve(
        PhaseState(GamePhase.NIGHT, 3),
        GamePhase.PAUSED,
    )

    assert paused.paused_from == GamePhase.NIGHT

    resumed = resolver.resolve(
        PhaseState(
            GamePhase.PAUSED,
            3,
            paused_from=GamePhase.NIGHT,
        ),
        GamePhase.NIGHT,
    )

    assert resumed.new_phase == GamePhase.NIGHT
    assert resumed.new_round_number == 3
    assert resumed.paused_from is None


def test_invalid_lobby_to_day_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.LOBBY, 0),
            GamePhase.DAY,
        )


def test_invalid_day_to_morning_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.DAY, 0),
            GamePhase.MORNING,
        )


def test_invalid_night_to_day_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.NIGHT, 0),
            GamePhase.DAY,
        )


def test_invalid_morning_to_day_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.MORNING, 0),
            GamePhase.DAY,
        )


def test_invalid_victory_check_same_round_day_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.VICTORY_CHECK, 0),
            GamePhase.DAY,
            new_round_number=0,
        )


def test_victory_check_cannot_skip_round():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.VICTORY_CHECK, 0),
            GamePhase.DAY,
            new_round_number=2,
        )


def test_day_to_night_cannot_change_round():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.DAY, 0),
            GamePhase.NIGHT,
            new_round_number=1,
        )


def test_night_to_morning_cannot_change_round():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.NIGHT, 0),
            GamePhase.MORNING,
            new_round_number=1,
        )


def test_negative_round_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.DAY, -1),
            GamePhase.NIGHT,
        )


def test_paused_state_requires_origin_phase():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.PAUSED, 2),
            GamePhase.DAY,
        )


def test_paused_game_over_origin_rejected():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(
                GamePhase.PAUSED,
                2,
                paused_from=GamePhase.GAME_OVER,
            ),
            GamePhase.DAY,
        )


def test_game_over_is_terminal():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.GAME_OVER, 3),
            GamePhase.DAY,
        )


def test_cancelled_is_terminal():
    resolver = PhaseTransitionResolver()

    with pytest.raises(PhaseTransitionError):
        resolver.resolve(
            PhaseState(GamePhase.CANCELLED, 3),
            GamePhase.LOBBY,
        )


def test_pause_does_not_change_round():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.VICTORY_CHECK, 4),
        GamePhase.PAUSED,
    )

    assert result.new_round_number == 4


def test_cancelled_preserves_round_number():
    resolver = PhaseTransitionResolver()

    result = resolver.resolve(
        PhaseState(GamePhase.DAY, 4),
        GamePhase.CANCELLED,
    )

    assert result.new_phase == GamePhase.CANCELLED
    assert result.new_round_number == 4


print("Phase transition tests completed.")