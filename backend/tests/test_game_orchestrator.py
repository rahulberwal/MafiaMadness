from app.config.loader import (
    load_power_configuration,
    load_role_configuration,
)
from app.engine.game_orchestrator import (
    GameOrchestrator,
    GameOrchestratorError,
)
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
    add_player,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.role_assignment import (
    AssignedRole,
    RoleAssignmentResult,
)
from app.engine.victory_resolution import VictoryOutcome


def make_state() -> RuntimeGameState:
    return RuntimeGameState(
        game_id="game-1",
        room_code="ABC123",
        phase_state=PhaseState(
            phase=GamePhase.LOBBY,
            round_number=0,
        ),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )


def make_role_setup_state() -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="game-role-setup",
        room_code="SETUP1",
        phase_state=PhaseState(
            phase=GamePhase.ROLE_ASSIGNMENT,
            round_number=0,
        ),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    players = [
        ("p1", "Player 1", 1),
        ("p2", "Player 2", 2),
        ("p3", "Player 3", 3),
        ("p4", "Player 4", 4),
        ("p5", "Player 5", 5),
        ("p6", "Player 6", 6),
        ("p7", "Player 7", 7),
        ("p8", "Player 8", 8),
    ]

    for player_id, display_name, seat in players:
        add_player(
            state,
            RuntimePlayerState(
                player_id=player_id,
                display_name=display_name,
                seat=seat,
            ),
        )

    return state


def make_role_assignment_result() -> RoleAssignmentResult:
    return RoleAssignmentResult(
        assignments=(
            AssignedRole(
                player_id="p1",
                role_id="godfather",
            ),
            AssignedRole(
                player_id="p2",
                role_id="speaker",
            ),
            AssignedRole(
                player_id="p3",
                role_id="commuter",
            ),
            AssignedRole(
                player_id="p4",
                role_id="cop",
            ),
            AssignedRole(
                player_id="p5",
                role_id="doctor",
            ),
            AssignedRole(
                player_id="p6",
                role_id="normal_villager",
            ),
            AssignedRole(
                player_id="p7",
                role_id="normal_villager",
            ),
            AssignedRole(
                player_id="p8",
                role_id="normal_villager",
            ),
        ),
        mafia_role_ids=(
            "godfather",
        ),
        villager_role_ids=(
            "speaker",
            "commuter",
            "cop",
            "doctor",
            "normal_villager",
            "normal_villager",
            "normal_villager",
        ),
        neutral_role_ids=(),
    )


def make_victory_state(
    players: list[tuple[str, str, str, str, bool, bool]],
    starting_core_players: int,
) -> RuntimeGameState:
    """
    Build a runtime state already positioned at VICTORY_CHECK.

    Each player tuple contains:
    player_id, display_name, current_role, current_alignment,
    alive, in_game
    """

    state = RuntimeGameState(
        game_id="game-victory",
        room_code="VICT01",
        phase_state=PhaseState(
            phase=GamePhase.VICTORY_CHECK,
            round_number=2,
        ),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
        starting_core_players=starting_core_players,
    )

    for seat, (
        player_id,
        display_name,
        current_role,
        current_alignment,
        alive,
        in_game,
    ) in enumerate(players, start=1):
        add_player(
            state,
            RuntimePlayerState(
                player_id=player_id,
                display_name=display_name,
                seat=seat,
                alive=alive,
                in_game=in_game,
                original_role=current_role,
                current_role=current_role,
                original_alignment=current_alignment,
                current_alignment=current_alignment,
                team=(
                    "GROUP_MAFIA"
                    if current_alignment == "MAFIA"
                    else current_alignment
                ),
            ),
        )

    return state


def test_start_role_assignment():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    result = orchestrator.start_role_assignment()

    assert result.previous_phase == GamePhase.LOBBY
    assert result.new_phase == GamePhase.ROLE_ASSIGNMENT
    assert result.new_round_number == 0
    assert state.phase_state.phase == GamePhase.ROLE_ASSIGNMENT

    print("start_role_assignment PASS")


def test_start_round_zero_day():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    result = orchestrator.start_round_zero_day()

    assert result.previous_phase == GamePhase.ROLE_ASSIGNMENT
    assert result.new_phase == GamePhase.DAY
    assert result.new_round_number == 0
    assert state.phase_state.phase == GamePhase.DAY
    assert state.phase_state.round_number == 0

    print("start_round_zero_day PASS")


def test_full_first_round_lifecycle():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.start_night()
    orchestrator.start_morning()
    result = orchestrator.start_victory_check()

    assert result.previous_phase == GamePhase.MORNING
    assert result.new_phase == GamePhase.VICTORY_CHECK
    assert result.new_round_number == 0

    result = orchestrator.start_next_day()

    assert result.previous_phase == GamePhase.VICTORY_CHECK
    assert result.new_phase == GamePhase.DAY
    assert result.previous_round_number == 0
    assert result.new_round_number == 1
    assert state.phase_state.phase == GamePhase.DAY
    assert state.phase_state.round_number == 1

    print("full_first_round_lifecycle PASS")


def test_multiple_rounds_advance_correctly():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()

    for expected_round in range(1, 6):
        orchestrator.start_night()
        orchestrator.start_morning()
        orchestrator.start_victory_check()
        orchestrator.start_next_day()

        assert state.phase_state.phase == GamePhase.DAY
        assert state.phase_state.round_number == expected_round

    print("multiple_rounds_advance_correctly PASS")


def test_pause_and_resume_day():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()

    result = orchestrator.pause()

    assert result.previous_phase == GamePhase.DAY
    assert result.new_phase == GamePhase.PAUSED
    assert state.phase_state.phase == GamePhase.PAUSED
    assert state.phase_state.paused_from == GamePhase.DAY
    assert state.phase_state.round_number == 0

    result = orchestrator.resume()

    assert result.previous_phase == GamePhase.PAUSED
    assert result.new_phase == GamePhase.DAY
    assert state.phase_state.phase == GamePhase.DAY
    assert state.phase_state.paused_from is None
    assert state.phase_state.round_number == 0

    print("pause_and_resume_day PASS")


def test_pause_and_resume_night():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.start_night()

    orchestrator.pause()

    assert state.phase_state.phase == GamePhase.PAUSED
    assert state.phase_state.paused_from == GamePhase.NIGHT

    orchestrator.resume()

    assert state.phase_state.phase == GamePhase.NIGHT
    assert state.phase_state.paused_from is None
    assert state.phase_state.round_number == 0

    print("pause_and_resume_night PASS")


def test_pause_and_resume_morning():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.start_night()
    orchestrator.start_morning()

    orchestrator.pause()
    orchestrator.resume()

    assert state.phase_state.phase == GamePhase.MORNING
    assert state.phase_state.paused_from is None
    assert state.phase_state.round_number == 0

    print("pause_and_resume_morning PASS")


def test_pause_and_resume_victory_check():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.start_night()
    orchestrator.start_morning()
    orchestrator.start_victory_check()

    orchestrator.pause()
    orchestrator.resume()

    assert state.phase_state.phase == GamePhase.VICTORY_CHECK
    assert state.phase_state.paused_from is None
    assert state.phase_state.round_number == 0

    print("pause_and_resume_victory_check PASS")


def test_cannot_resume_unpaused_game():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    try:
        orchestrator.resume()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    print("cannot_resume_unpaused_game PASS")


def test_cannot_start_day_without_role_assignment():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    try:
        orchestrator.start_round_zero_day()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    print("cannot_start_day_without_role_assignment PASS")


def test_cannot_start_next_day_before_victory_check():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()

    try:
        orchestrator.start_next_day()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    print("cannot_start_next_day_before_victory_check PASS")


def test_game_over_is_terminal():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.end_game()

    assert state.phase_state.phase == GamePhase.GAME_OVER

    try:
        orchestrator.start_night()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    try:
        orchestrator.pause()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    print("game_over_is_terminal PASS")


def test_cancel_is_terminal():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    orchestrator.start_role_assignment()
    orchestrator.start_round_zero_day()
    orchestrator.cancel_game()

    assert state.phase_state.phase == GamePhase.CANCELLED

    try:
        orchestrator.start_night()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    print("cancel_is_terminal PASS")


def test_current_phase_and_round():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    assert orchestrator.current_phase() == GamePhase.LOBBY
    assert orchestrator.current_round() == 0

    orchestrator.start_role_assignment()

    assert orchestrator.current_phase() == GamePhase.ROLE_ASSIGNMENT
    assert orchestrator.current_round() == 0

    print("current_phase_and_round PASS")


def test_transition_result_does_not_mutate_old_phase_state():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    original_phase_state = state.phase_state

    orchestrator.start_role_assignment()

    assert original_phase_state.phase == GamePhase.LOBBY
    assert original_phase_state.round_number == 0
    assert state.phase_state.phase == GamePhase.ROLE_ASSIGNMENT

    print("transition_result_does_not_mutate_old_phase_state PASS")


def test_setup_roles_and_start_round_zero():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    assignment_result = make_role_assignment_result()

    orchestrator = GameOrchestrator(state)

    result = orchestrator.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    assert result.previous_phase == GamePhase.ROLE_ASSIGNMENT
    assert result.new_phase == GamePhase.DAY
    assert result.new_round_number == 0
    assert state.phase_state.phase == GamePhase.DAY
    assert state.phase_state.round_number == 0

    assert state.starting_core_players == 8

    assert state.players["p1"].original_role == "godfather"
    assert state.players["p1"].current_role == "godfather"
    assert state.players["p1"].current_alignment == "MAFIA"

    assert state.players["p2"].original_role == "speaker"
    assert state.players["p2"].current_role == "speaker"
    assert state.players["p2"].current_alignment == "VILLAGER"

    assert state.players["p3"].original_role == "commuter"
    assert state.players["p3"].current_role == "commuter"

    print("setup_roles_and_start_round_zero PASS")


def test_round_zero_disables_all_powers_without_consuming_uses():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    assignment_result = make_role_assignment_result()

    orchestrator = GameOrchestrator(state)

    orchestrator.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    speaker_powers = state.players["p2"].powers
    commuter_powers = state.players["p3"].powers

    assert speaker_powers is not None
    assert commuter_powers is not None

    assert speaker_powers["dead_role_request"]["enabled"] is False
    assert speaker_powers["dead_role_request"]["uses_remaining"] == 2

    assert commuter_powers["self_night_immunity"]["enabled"] is False
    assert commuter_powers["self_night_immunity"]["uses_remaining"] == 3

    for player in state.players.values():
        assert player.powers is not None

        for power in player.powers.values():
            assert power["enabled"] is False

    print("round_zero_disables_all_powers_without_consuming_uses PASS")


def test_start_round_zero_night_reenables_powers_without_consuming_uses():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    assignment_result = make_role_assignment_result()

    orchestrator = GameOrchestrator(state)
    orchestrator.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    before = state.players["p2"].powers["dead_role_request"]["uses_remaining"]
    result = orchestrator.start_night()

    assert result.new_phase == GamePhase.NIGHT
    assert result.new_round_number == 0
    assert state.players["p2"].powers["dead_role_request"]["enabled"] is True
    assert state.players["p2"].powers["dead_role_request"]["uses_remaining"] == before


def test_role_setup_preserves_player_identity_and_seats():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    assignment_result = make_role_assignment_result()

    original_identity = {
        player_id: (
            player.display_name,
            player.seat,
            player.alive,
            player.in_game,
            player.connection_state,
        )
        for player_id, player in state.players.items()
    }

    orchestrator = GameOrchestrator(state)

    orchestrator.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    for player_id, player in state.players.items():
        assert (
            player.display_name,
            player.seat,
            player.alive,
            player.in_game,
            player.connection_state,
        ) == original_identity[player_id]

    print("role_setup_preserves_player_identity_and_seats PASS")


def test_role_setup_rejects_assignment_player_mismatch():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()

    assignment_result = make_role_assignment_result()

    assignment_result = RoleAssignmentResult(
        assignments=assignment_result.assignments[:-1],
        mafia_role_ids=assignment_result.mafia_role_ids,
        villager_role_ids=assignment_result.villager_role_ids[:-1],
        neutral_role_ids=assignment_result.neutral_role_ids,
    )

    orchestrator = GameOrchestrator(state)

    try:
        orchestrator.setup_roles_and_start_round_zero(
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    assert state.phase_state.phase == GamePhase.ROLE_ASSIGNMENT
    assert state.starting_core_players is None

    print("role_setup_rejects_assignment_player_mismatch PASS")


def test_role_setup_cannot_be_run_twice():
    state = make_role_setup_state()
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    assignment_result = make_role_assignment_result()

    orchestrator = GameOrchestrator(state)

    orchestrator.setup_roles_and_start_round_zero(
        assignment_result=assignment_result,
        role_config=role_config,
        power_config=power_config,
    )

    try:
        orchestrator.setup_roles_and_start_round_zero(
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    assert state.phase_state.phase == GamePhase.DAY
    assert state.starting_core_players == 8

    print("role_setup_cannot_be_run_twice PASS")


def test_victory_check_continue_starts_next_day():
    state = make_victory_state(
        players=[
            ("m1", "Mafia", "godfather", "MAFIA", True, True),
            ("v1", "Villager 1", "normal_villager", "VILLAGER", True, True),
            ("v2", "Villager 2", "normal_villager", "VILLAGER", True, True),
            ("v3", "Villager 3", "normal_villager", "VILLAGER", True, True),
            ("v4", "Villager 4", "normal_villager", "VILLAGER", True, True),
            ("v5", "Villager 5", "normal_villager", "VILLAGER", True, True),
            ("v6", "Villager 6", "normal_villager", "VILLAGER", True, True),
        ],
        starting_core_players=8,
    )

    orchestrator = GameOrchestrator(state)

    result = orchestrator.resolve_victory_check()

    assert result.evaluation.outcome == VictoryOutcome.CONTINUE
    assert result.evaluation.living_mafia == 1
    assert result.evaluation.living_villagers == 6
    assert result.evaluation.check_activated is True

    assert result.transition.previous_phase == GamePhase.VICTORY_CHECK
    assert result.transition.new_phase == GamePhase.DAY
    assert result.transition.previous_round_number == 2
    assert result.transition.new_round_number == 3

    assert state.phase_state.phase == GamePhase.DAY
    assert state.phase_state.round_number == 3

    print("victory_check_continue_starts_next_day PASS")


def test_all_mafia_eliminated_ends_game():
    state = make_victory_state(
        players=[
            ("m1", "Mafia", "godfather", "MAFIA", False, True),
            ("v1", "Villager 1", "normal_villager", "VILLAGER", True, True),
            ("v2", "Villager 2", "normal_villager", "VILLAGER", True, True),
            ("v3", "Villager 3", "normal_villager", "VILLAGER", True, True),
            ("v4", "Villager 4", "normal_villager", "VILLAGER", True, True),
            ("v5", "Villager 5", "normal_villager", "VILLAGER", True, True),
            ("v6", "Villager 6", "normal_villager", "VILLAGER", True, True),
        ],
        starting_core_players=8,
    )

    orchestrator = GameOrchestrator(state)

    result = orchestrator.resolve_victory_check()

    assert result.evaluation.outcome == VictoryOutcome.VILLAGER_WIN
    assert result.evaluation.living_mafia == 0
    assert result.evaluation.all_mafia_eliminated is True

    assert result.transition.previous_phase == GamePhase.VICTORY_CHECK
    assert result.transition.new_phase == GamePhase.GAME_OVER
    assert state.phase_state.phase == GamePhase.GAME_OVER

    print("all_mafia_eliminated_ends_game PASS")


def test_mafia_ratio_ends_game():
    state = make_victory_state(
        players=[
            ("m1", "Mafia", "godfather", "MAFIA", True, True),
            ("v1", "Villager 1", "normal_villager", "VILLAGER", True, True),
            ("v2", "Villager 2", "normal_villager", "VILLAGER", True, True),
            ("v3", "Villager 3", "normal_villager", "VILLAGER", True, True),
        ],
        starting_core_players=8,
    )

    orchestrator = GameOrchestrator(state)

    result = orchestrator.resolve_victory_check()

    assert result.evaluation.outcome == VictoryOutcome.MAFIA_WIN
    assert result.evaluation.living_mafia == 1
    assert result.evaluation.living_villagers == 3
    assert result.evaluation.mafia_ratio_met is True

    assert result.transition.previous_phase == GamePhase.VICTORY_CHECK
    assert result.transition.new_phase == GamePhase.GAME_OVER
    assert state.phase_state.phase == GamePhase.GAME_OVER

    print("mafia_ratio_ends_game PASS")


def test_don_counts_as_two_effective_mafia():
    state = make_victory_state(
        players=[
            ("m1", "Don", "don", "MAFIA", True, True),
            ("v1", "Villager 1", "normal_villager", "VILLAGER", True, True),
            ("v2", "Villager 2", "normal_villager", "VILLAGER", True, True),
            ("v3", "Villager 3", "normal_villager", "VILLAGER", True, True),
            ("v4", "Villager 4", "normal_villager", "VILLAGER", True, True),
            ("v5", "Villager 5", "normal_villager", "VILLAGER", True, True),
        ],
        starting_core_players=7,
    )

    orchestrator = GameOrchestrator(state)

    result = orchestrator.resolve_victory_check()

    assert result.evaluation.living_mafia == 2
    assert result.evaluation.living_villagers == 5
    assert result.evaluation.mafia_ratio_met is False
    assert result.evaluation.outcome == VictoryOutcome.CONTINUE
    assert state.phase_state.phase == GamePhase.DAY

    print("don_counts_as_two_effective_mafia PASS")


def test_neutral_players_are_excluded_from_victory_core():
    state = make_victory_state(
        players=[
            ("m1", "Mafia", "godfather", "MAFIA", True, True),
            ("v1", "Villager 1", "normal_villager", "VILLAGER", True, True),
            ("v2", "Villager 2", "normal_villager", "VILLAGER", True, True),
            ("v3", "Villager 3", "normal_villager", "VILLAGER", True, True),
            ("n1", "Jester", "jester", "NEUTRAL", True, True),
            ("n2", "Boom", "boom", "NEUTRAL", True, True),
        ],
        starting_core_players=4,
    )

    orchestrator = GameOrchestrator(state)

    result = orchestrator.resolve_victory_check()

    assert result.evaluation.living_mafia == 1
    assert result.evaluation.living_villagers == 3
    assert result.evaluation.living_core_players == 4
    assert result.evaluation.outcome == VictoryOutcome.MAFIA_WIN
    assert state.phase_state.phase == GamePhase.GAME_OVER

    print("neutral_players_are_excluded_from_victory_core PASS")


def test_victory_check_requires_victory_check_phase():
    state = make_state()
    orchestrator = GameOrchestrator(state)

    try:
        orchestrator.resolve_victory_check()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    assert state.phase_state.phase == GamePhase.LOBBY

    print("victory_check_requires_victory_check_phase PASS")


def test_victory_check_requires_starting_core():
    state = make_state()

    state.phase_state = PhaseState(
        phase=GamePhase.VICTORY_CHECK,
        round_number=0,
    )

    add_player(
        state,
        RuntimePlayerState(
            player_id="m1",
            display_name="Mafia",
            seat=1,
            original_role="godfather",
            current_role="godfather",
            original_alignment="MAFIA",
            current_alignment="MAFIA",
            team="GROUP_MAFIA",
        ),
    )

    orchestrator = GameOrchestrator(state)

    try:
        orchestrator.resolve_victory_check()
        raise AssertionError("Expected GameOrchestratorError")
    except GameOrchestratorError:
        pass

    assert state.phase_state.phase == GamePhase.VICTORY_CHECK

    print("victory_check_requires_starting_core PASS")


def run_all_tests():
    test_start_role_assignment()
    test_start_round_zero_day()
    test_full_first_round_lifecycle()
    test_multiple_rounds_advance_correctly()
    test_pause_and_resume_day()
    test_pause_and_resume_night()
    test_pause_and_resume_morning()
    test_pause_and_resume_victory_check()
    test_cannot_resume_unpaused_game()
    test_cannot_start_day_without_role_assignment()
    test_cannot_start_next_day_before_victory_check()
    test_game_over_is_terminal()
    test_cancel_is_terminal()
    test_current_phase_and_round()
    test_transition_result_does_not_mutate_old_phase_state()
    test_setup_roles_and_start_round_zero()
    test_round_zero_disables_all_powers_without_consuming_uses()
    test_role_setup_preserves_player_identity_and_seats()
    test_role_setup_rejects_assignment_player_mismatch()
    test_role_setup_cannot_be_run_twice()
    test_victory_check_continue_starts_next_day()
    test_all_mafia_eliminated_ends_game()
    test_mafia_ratio_ends_game()
    test_don_counts_as_two_effective_mafia()
    test_neutral_players_are_excluded_from_victory_core()
    test_victory_check_requires_victory_check_phase()
    test_victory_check_requires_starting_core()

    print("Game orchestrator tests completed.")


if __name__ == "__main__":
    run_all_tests()