from app.config.loader import (
    load_power_configuration,
    load_role_configuration,
    validate_configuration_references,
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
from app.engine.runtime_role_setup import (
    RuntimeRoleSetup,
    RuntimeRoleSetupError,
    apply_role_assignment,
)


def make_state(player_ids: list[str]) -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="game-1",
        room_code="ABC123",
        phase_state=PhaseState(
            phase=GamePhase.ROLE_ASSIGNMENT,
            round_number=0,
        ),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    for seat, player_id in enumerate(player_ids, start=1):
        state.players[player_id] = RuntimePlayerState(
            player_id=player_id,
            display_name=f"Player {player_id}",
            seat=seat,
        )

    return state


def make_assignment(
    player_id: str,
    role_id: str,
) -> AssignedRole:
    return AssignedRole(
        player_id=player_id,
        role_id=role_id,
    )


def test_real_configuration_loads():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    validate_configuration_references(
        role_configuration=role_config,
        power_configuration=power_config,
    )

    assert role_config.roles
    assert power_config.powers

    print("real_configuration_loads PASS")


def test_apply_role_assignment():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1", "p2", "p3"])

    assignments = (
        make_assignment("p1", "normal_villager"),
        make_assignment("p2", "cop"),
        make_assignment("p3", "doctor"),
    )

    assignment_result = RoleAssignmentResult(
        assignments=assignments,
        mafia_role_ids=(),
        villager_role_ids=(
            "normal_villager",
            "cop",
            "doctor",
        ),
        neutral_role_ids=(),
    )

    role_states = apply_role_assignment(
        state=state,
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    assert len(role_states) == 3

    assert state.players["p1"].original_role == "normal_villager"
    assert state.players["p1"].current_role == "normal_villager"

    assert state.players["p2"].original_role == "cop"
    assert state.players["p2"].current_role == "cop"
    assert "check_alignment" in state.players["p2"].powers

    assert state.players["p3"].original_role == "doctor"
    assert state.players["p3"].current_role == "doctor"
    assert "protect" in state.players["p3"].powers

    print("apply_role_assignment PASS")


def test_role_state_preserves_player_identity():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1"])

    player = state.players["p1"]
    original_display_name = player.display_name
    original_seat = player.seat
    original_alive = player.alive
    original_in_game = player.in_game
    original_connection_state = player.connection_state

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p1", "cop"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop",),
        neutral_role_ids=(),
    )

    apply_role_assignment(
        state=state,
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    player = state.players["p1"]

    assert player.display_name == original_display_name
    assert player.seat == original_seat
    assert player.alive is original_alive
    assert player.in_game is original_in_game
    assert player.connection_state == original_connection_state

    print("role_state_preserves_player_identity PASS")


def test_role_history_starts_with_initial_assignment():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1"])

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p1", "cop"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop",),
        neutral_role_ids=(),
    )

    apply_role_assignment(
        state=state,
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    history = state.players["p1"].role_history

    assert history is not None
    assert len(history) == 1
    assert history[0]["role"] == "cop"
    assert history[0]["reason"] == "INITIAL_ASSIGNMENT"

    print("role_history_starts_with_initial_assignment PASS")


def test_assignment_player_mismatch_rejected():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1", "p2"])

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p1", "cop"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop",),
        neutral_role_ids=(),
    )

    try:
        apply_role_assignment(
            state=state,
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )
        raise AssertionError("Expected RuntimeRoleSetupError")
    except RuntimeRoleSetupError:
        pass

    print("assignment_player_mismatch_rejected PASS")


def test_unknown_assigned_player_rejected():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1"])

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p2", "cop"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop",),
        neutral_role_ids=(),
    )

    try:
        apply_role_assignment(
            state=state,
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )
        raise AssertionError("Expected RuntimeRoleSetupError")
    except RuntimeRoleSetupError:
        pass

    print("unknown_assigned_player_rejected PASS")


def test_inactive_player_assignment_rejected():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1", "p2"])
    state.players["p2"].in_game = False
    state.players["p2"].alive = False

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p1", "cop"),
            make_assignment("p2", "doctor"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop", "doctor"),
        neutral_role_ids=(),
    )

    try:
        apply_role_assignment(
            state=state,
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )
        raise AssertionError("Expected RuntimeRoleSetupError")
    except RuntimeRoleSetupError:
        pass

    print("inactive_player_assignment_rejected PASS")


def test_facade_matches_function():
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    state = make_state(["p1"])

    assignment_result = RoleAssignmentResult(
        assignments=(
            make_assignment("p1", "cop"),
        ),
        mafia_role_ids=(),
        villager_role_ids=("cop",),
        neutral_role_ids=(),
    )

    setup = RuntimeRoleSetup()

    role_states = setup.apply(
        state=state,
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    assert len(role_states) == 1
    assert state.players["p1"].current_role == "cop"

    print("facade_matches_function PASS")


def run_all_tests():
    test_real_configuration_loads()
    test_apply_role_assignment()
    test_role_state_preserves_player_identity()
    test_role_history_starts_with_initial_assignment()
    test_assignment_player_mismatch_rejected()
    test_unknown_assigned_player_rejected()
    test_inactive_player_assignment_rejected()
    test_facade_matches_function()

    print("Runtime role setup tests completed.")


if __name__ == "__main__":
    run_all_tests()