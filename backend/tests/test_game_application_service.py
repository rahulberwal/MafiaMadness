from unittest.mock import MagicMock

import pytest

from app.engine.game_orchestrator import (
    OrchestratorTransition,
    VictoryCheckResult,
)
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.role_assignment import (
    AssignedRole,
    RoleAssignmentResult,
)
from app.engine.victory_resolution import (
    VictoryEvaluation,
    VictoryOutcome,
)
from app.services.game_application_service import (
    GameApplicationService,
    GameApplicationServiceError,
)


def make_state(
    *,
    phase: GamePhase = GamePhase.LOBBY,
    round_number: int = 0,
) -> RuntimeGameState:
    """Create a minimal runtime state for application-service tests."""

    state = RuntimeGameState(
        game_id="application-service-test",
        room_code="APP001",
        phase_state=PhaseState(
            phase=phase,
            round_number=round_number,
        ),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    state.players["p1"] = RuntimePlayerState(
        player_id="p1",
        display_name="Player 1",
        seat=1,
        alive=True,
        in_game=True,
    )

    state.players["p2"] = RuntimePlayerState(
        player_id="p2",
        display_name="Player 2",
        seat=2,
        alive=True,
        in_game=True,
    )

    return state


def make_transition(
    *,
    previous_phase: GamePhase,
    new_phase: GamePhase,
    previous_round: int = 0,
    new_round: int = 0,
) -> OrchestratorTransition:
    """Create a deterministic orchestrator transition."""

    return OrchestratorTransition(
        previous_phase=previous_phase,
        new_phase=new_phase,
        previous_round_number=previous_round,
        new_round_number=new_round,
    )


def make_assignment_result() -> RoleAssignmentResult:
    """Create a valid role-assignment result."""

    return RoleAssignmentResult(
        assignments=(
            AssignedRole(
                player_id="p1",
                role_id="godfather",
            ),
            AssignedRole(
                player_id="p2",
                role_id="normal_villager",
            ),
        ),
        mafia_role_ids=("godfather",),
        villager_role_ids=("normal_villager",),
        neutral_role_ids=(),
    )


def make_service(
    state: RuntimeGameState,
) -> GameApplicationService:
    """Create the service with mocked persistence."""

    service = GameApplicationService(
        session=MagicMock(),
        state=state,
    )

    service.persistence = MagicMock()

    return service


def test_start_role_assignment_delegates_and_synchronizes():
    state = make_state()
    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.LOBBY,
        new_phase=GamePhase.ROLE_ASSIGNMENT,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.start_role_assignment.return_value = transition

    response = service.start_role_assignment()

    assert response.transition == transition

    service.orchestrator.start_role_assignment.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_start_role_assignment_rejects_wrong_phase():
    state = make_state(
        phase=GamePhase.NIGHT,
        round_number=1,
    )

    service = make_service(state)

    with pytest.raises(GameApplicationServiceError):
        service.start_role_assignment()

    service.persistence.synchronize_state.assert_not_called()


def test_setup_roles_and_start_round_zero_records_role_events():
    state = make_state(
        phase=GamePhase.ROLE_ASSIGNMENT,
        round_number=0,
    )

    service = make_service(state)

    assignment_result = make_assignment_result()

    transition = make_transition(
        previous_phase=GamePhase.ROLE_ASSIGNMENT,
        new_phase=GamePhase.DAY,
        previous_round=0,
        new_round=0,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.setup_roles_and_start_round_zero.return_value = (
        transition
    )

    role_config = MagicMock()
    power_config = MagicMock()

    state.starting_core_players = 2

    response = service.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    assert response.transition == transition
    assert response.starting_core_players == 2

    service.orchestrator.setup_roles_and_start_round_zero.assert_called_once_with(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    service.persistence.synchronize_state.assert_called_once_with(state)

    assert service.persistence.record_role_assigned.call_count == 2

    service.persistence.record_role_assigned.assert_any_call(
        state=state,
        player_id="p1",
        role_id="godfather",
    )

    service.persistence.record_role_assigned.assert_any_call(
        state=state,
        player_id="p2",
        role_id="normal_villager",
    )

    service.persistence.record_round_started.assert_called_once_with(state)


def test_setup_roles_requires_starting_core_after_orchestrator():
    state = make_state(
        phase=GamePhase.ROLE_ASSIGNMENT,
        round_number=0,
    )

    service = make_service(state)

    service.orchestrator = MagicMock()

    transition = make_transition(
        previous_phase=GamePhase.ROLE_ASSIGNMENT,
        new_phase=GamePhase.DAY,
        previous_round=0,
        new_round=0,
    )

    service.orchestrator.setup_roles_and_start_round_zero.return_value = (
        transition
    )

    with pytest.raises(GameApplicationServiceError):
        service.setup_roles_and_start_round_zero(
            assignment_result=make_assignment_result(),
            role_config=MagicMock(),
            power_config=MagicMock(),
        )

    assert service.persistence.record_role_assigned.call_count == 2
    service.persistence.record_round_started.assert_called_once_with(state)


def test_start_night_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=0,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.DAY,
        new_phase=GamePhase.NIGHT,
        previous_round=0,
        new_round=0,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.start_night.return_value = transition

    response = service.start_night()

    assert response.transition == transition

    service.orchestrator.start_night.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_start_morning_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.NIGHT,
        round_number=0,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.NIGHT,
        new_phase=GamePhase.MORNING,
        previous_round=0,
        new_round=0,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.start_morning.return_value = transition

    response = service.start_morning()

    assert response.transition == transition

    service.orchestrator.start_morning.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_start_victory_check_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.MORNING,
        round_number=1,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.MORNING,
        new_phase=GamePhase.VICTORY_CHECK,
        previous_round=1,
        new_round=1,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.start_victory_check.return_value = transition

    response = service.start_victory_check()

    assert response.transition == transition

    service.orchestrator.start_victory_check.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_resolve_victory_continue_records_next_round_start():
    state = make_state(
        phase=GamePhase.VICTORY_CHECK,
        round_number=1,
    )

    service = make_service(state)

    state.starting_core_players = 9

    transition = make_transition(
        previous_phase=GamePhase.VICTORY_CHECK,
        new_phase=GamePhase.DAY,
        previous_round=1,
        new_round=2,
    )

    evaluation = VictoryEvaluation(
        outcome=VictoryOutcome.CONTINUE,
        living_mafia=2,
        living_villagers=5,
        living_core_players=7,
        check_activated=True,
        activation_threshold=7,
        mafia_ratio_met=False,
        all_mafia_eliminated=False,
    )

    victory_result = VictoryCheckResult(
        evaluation=evaluation,
        transition=transition,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.resolve_victory_check.return_value = victory_result

    response = service.resolve_victory_check()

    assert response.result == victory_result

    service.orchestrator.resolve_victory_check.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)
    service.persistence.record_victory_declared.assert_not_called()
    service.persistence.record_round_started.assert_called_once_with(state)


def test_resolve_victory_win_records_victory():
    state = make_state(
        phase=GamePhase.VICTORY_CHECK,
        round_number=3,
    )

    service = make_service(state)

    state.starting_core_players = 9

    transition = make_transition(
        previous_phase=GamePhase.VICTORY_CHECK,
        new_phase=GamePhase.GAME_OVER,
        previous_round=3,
        new_round=3,
    )

    evaluation = VictoryEvaluation(
        outcome=VictoryOutcome.VILLAGER_WIN,
        living_mafia=0,
        living_villagers=4,
        living_core_players=4,
        check_activated=True,
        activation_threshold=7,
        mafia_ratio_met=False,
        all_mafia_eliminated=True,
    )

    victory_result = VictoryCheckResult(
        evaluation=evaluation,
        transition=transition,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.resolve_victory_check.return_value = victory_result

    response = service.resolve_victory_check()

    assert response.result == victory_result

    service.orchestrator.resolve_victory_check.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)

    service.persistence.record_victory_declared.assert_called_once_with(
        state=state,
        outcome="VILLAGER_WIN",
        data={
            "starting_core_players": 9,
        },
    )

    service.persistence.record_round_started.assert_not_called()


def test_pause_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=2,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.DAY,
        new_phase=GamePhase.PAUSED,
        previous_round=2,
        new_round=2,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.pause.return_value = transition

    response = service.pause()

    assert response.transition == transition

    service.orchestrator.pause.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_resume_from_pause_records_day_start():
    state = make_state(
        phase=GamePhase.PAUSED,
        round_number=2,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.PAUSED,
        new_phase=GamePhase.DAY,
        previous_round=2,
        new_round=2,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.resume.return_value = transition

    response = service.resume()

    assert response.transition == transition

    service.orchestrator.resume.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)
    service.persistence.record_round_started.assert_called_once_with(state)


def test_end_game_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=2,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.DAY,
        new_phase=GamePhase.GAME_OVER,
        previous_round=2,
        new_round=2,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.end_game.return_value = transition

    response = service.end_game()

    assert response.transition == transition

    service.orchestrator.end_game.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_cancel_game_delegates_and_synchronizes():
    state = make_state(
        phase=GamePhase.LOBBY,
        round_number=0,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.LOBBY,
        new_phase=GamePhase.CANCELLED,
        previous_round=0,
        new_round=0,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.cancel_game.return_value = transition

    response = service.cancel_game()

    assert response.transition == transition

    service.orchestrator.cancel_game.assert_called_once_with()
    service.persistence.synchronize_state.assert_called_once_with(state)


def test_terminal_game_cannot_be_paused():
    state = make_state(
        phase=GamePhase.GAME_OVER,
        round_number=4,
    )

    service = make_service(state)

    with pytest.raises(GameApplicationServiceError):
        service.pause()

    service.persistence.synchronize_state.assert_not_called()


def test_terminal_game_cannot_be_cancelled():
    state = make_state(
        phase=GamePhase.CANCELLED,
        round_number=4,
    )

    service = make_service(state)

    with pytest.raises(GameApplicationServiceError):
        service.cancel_game()

    service.persistence.synchronize_state.assert_not_called()


def test_application_service_does_not_commit_or_rollback():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=1,
    )

    service = make_service(state)

    transition = make_transition(
        previous_phase=GamePhase.DAY,
        new_phase=GamePhase.NIGHT,
        previous_round=1,
        new_round=1,
    )

    service.orchestrator = MagicMock()
    service.orchestrator.start_night.return_value = transition

    service.start_night()

    service.session.commit.assert_not_called()
    service.session.rollback.assert_not_called()


def test_orchestrator_error_is_translated_to_application_error():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=1,
    )

    service = make_service(state)

    service.orchestrator = MagicMock()

    from app.engine.game_orchestrator import GameOrchestratorError

    service.orchestrator.start_night.side_effect = GameOrchestratorError(
        "orchestrator failure"
    )

    with pytest.raises(
        GameApplicationServiceError,
        match="orchestrator failure",
    ):
        service.start_night()

    service.persistence.synchronize_state.assert_not_called()