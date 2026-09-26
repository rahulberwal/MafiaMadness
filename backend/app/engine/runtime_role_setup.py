from app.config.power_models import PowerConfiguration
from app.config.role_models import RoleConfiguration
from app.engine.game_state import (
    GameStateError,
    RuntimeGameState,
)
from app.engine.role_assignment import RoleAssignmentResult
from app.engine.role_initialization import (
    InitialRoleState,
    initialize_role_states,
)


class RuntimeRoleSetupError(Exception):
    """Raised when role assignment cannot be applied to runtime state."""


def _apply_role_state(
    state: RuntimeGameState,
    role_state: InitialRoleState,
) -> None:
    """Apply one initialized role state to an existing runtime player."""

    player = state.players.get(role_state.player_id)

    if player is None:
        raise RuntimeRoleSetupError(
            f"Role assignment references unknown player "
            f"'{role_state.player_id}'."
        )

    if not player.in_game:
        raise RuntimeRoleSetupError(
            f"Role assignment references player "
            f"'{role_state.player_id}', who is not in the game."
        )

    player.original_role = role_state.original_role
    player.current_role = role_state.current_role
    player.original_alignment = role_state.original_alignment
    player.current_alignment = role_state.current_alignment
    player.team = role_state.team
    player.statuses = list(role_state.statuses)
    player.powers = role_state.powers
    player.role_history = list(role_state.role_history)
    player.action_history = []


def apply_role_assignment(
    state: RuntimeGameState,
    assignment_result: RoleAssignmentResult,
    role_config: RoleConfiguration,
    power_config: PowerConfiguration,
) -> tuple[InitialRoleState, ...]:
    """
    Initialize and apply role state to every player in a runtime game.

    The function does not create or remove players.
    Player identity, seat, connection state, and alive/in-game state
    remain unchanged.
    """

    assignment_player_ids = {
        assignment.player_id
        for assignment in assignment_result.assignments
    }

    runtime_player_ids = {
        player_id
        for player_id, player in state.players.items()
        if player.in_game
    }

    if assignment_player_ids != runtime_player_ids:
        missing = runtime_player_ids - assignment_player_ids
        extra = assignment_player_ids - runtime_player_ids

        details: list[str] = []

        if missing:
            details.append(
                "missing assignments for: "
                + ", ".join(sorted(missing))
            )

        if extra:
            details.append(
                "assignments for unknown/inactive players: "
                + ", ".join(sorted(extra))
            )

        raise RuntimeRoleSetupError(
            "Role assignment does not match the current in-game players. "
            + "; ".join(details)
        )

    try:
        role_states = initialize_role_states(
            assignment_result=assignment_result,
            config=role_config,
            power_config=power_config,
        )
    except Exception as exc:
        raise RuntimeRoleSetupError(
            f"Role initialization failed: {exc}"
        ) from exc

    for role_state in role_states:
        try:
            _apply_role_state(
                state=state,
                role_state=role_state,
            )
        except GameStateError as exc:
            raise RuntimeRoleSetupError(str(exc)) from exc

    return role_states


class RuntimeRoleSetup:
    """Facade for applying validated role assignments to runtime state."""

    def apply(
        self,
        state: RuntimeGameState,
        assignment_result: RoleAssignmentResult,
        role_config: RoleConfiguration,
        power_config: PowerConfiguration,
    ) -> tuple[InitialRoleState, ...]:
        """Initialize and apply all assigned roles."""

        return apply_role_assignment(
            state=state,
            assignment_result=assignment_result,
            role_config=role_config,
            power_config=power_config,
        )