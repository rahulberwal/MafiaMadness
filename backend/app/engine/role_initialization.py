from dataclasses import dataclass
from typing import Any

from app.config.power_models import PowerConfiguration, PowerUsage
from app.config.role_models import RoleConfiguration
from app.engine.role_assignment import AssignedRole, RoleAssignmentResult


class RoleInitializationError(Exception):
    """Raised when a player's initial role state cannot be created."""


@dataclass(frozen=True)
class InitialRoleState:
    """Initial runtime state for one player."""

    player_id: str
    original_role: str
    current_role: str
    original_alignment: str
    current_alignment: str
    team: str
    statuses: tuple[str, ...]
    powers: dict[str, dict[str, Any]]
    role_history: tuple[dict[str, Any], ...]


def _role_map(config: RoleConfiguration) -> dict[str, object]:
    """Create a role ID to role definition lookup."""

    return {
        role.id: role
        for role in config.roles
    }


def _build_power_state(
    role: object,
    power_config: PowerConfiguration,
) -> dict[str, dict[str, Any]]:
    """
    Build the initial runtime state for a role's powers.

    Usage categories and finite usage limits come from
    the power configuration.
    """

    powers: dict[str, dict[str, Any]] = {}

    for power_id in role.active_powers:
        power_definition = power_config.powers.get(power_id)

        if power_definition is None:
            raise RoleInitializationError(
                f"Role '{role.id}' references unknown power "
                f"'{power_id}'."
            )

        powers[power_id] = {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": (
                role.power_usage_overrides.get(power_id, power_definition.usage).value
            ),
            "uses_remaining": _initial_uses_remaining(
                role.power_usage_overrides.get(power_id, power_definition.usage),
                power_definition.max_uses,
            ),
        }

    for power_id in role.passive_powers:
        power_definition = power_config.powers.get(power_id)

        if power_definition is None:
            raise RoleInitializationError(
                f"Role '{role.id}' references unknown power "
                f"'{power_id}'."
            )

        powers[power_id] = {
            "enabled": True,
            "kind": "PASSIVE",
            "usage": (
                role.power_usage_overrides.get(power_id, power_definition.usage).value
            ),
            "uses_remaining": _initial_uses_remaining(
                role.power_usage_overrides.get(power_id, power_definition.usage),
                power_definition.max_uses,
            ),
        }

    return powers


def _initial_uses_remaining(
    usage: PowerUsage,
    max_uses: int | None,
) -> int | None:
    """
    Determine the initial runtime usage state for a power.

    REPEATABLE powers have no finite usage count.
    ONCE powers begin with one use.
    LIMITED powers use their configured max_uses value.
    PASSIVE powers are not consumed.
    """

    if usage == PowerUsage.REPEATABLE:
        return None

    if usage == PowerUsage.ONCE:
        return 1

    if usage == PowerUsage.LIMITED:
        if max_uses is None:
            raise RoleInitializationError(
                "LIMITED powers must define max_uses."
            )

        return max_uses

    if usage == PowerUsage.PASSIVE:
        return None

    raise RoleInitializationError(
        f"Unsupported power usage type: '{usage}'."
    )


def initialize_role_state(
    assignment: AssignedRole,
    config: RoleConfiguration,
    power_config: PowerConfiguration,
) -> InitialRoleState:
    """Create the initial runtime state for one assigned role."""

    role_map = _role_map(config)

    role = role_map.get(assignment.role_id)

    if role is None:
        raise RoleInitializationError(
            f"Unknown role: '{assignment.role_id}'."
        )

    powers = _build_power_state(
        role=role,
        power_config=power_config,
    )

    role_history_entry = {
        "role": role.id,
        "reason": "INITIAL_ASSIGNMENT",
    }

    return InitialRoleState(
        player_id=assignment.player_id,
        original_role=role.id,
        current_role=role.id,
        original_alignment=role.alignment,
        current_alignment=role.alignment,
        team=role.team,
        statuses=(),
        powers=powers,
        role_history=(role_history_entry,),
    )


def initialize_role_states(
    assignment_result: RoleAssignmentResult,
    config: RoleConfiguration,
    power_config: PowerConfiguration,
) -> tuple[InitialRoleState, ...]:
    """Initialize runtime role state for every assigned player."""

    states: list[InitialRoleState] = []

    for assignment in assignment_result.assignments:
        states.append(
            initialize_role_state(
                assignment=assignment,
                config=config,
                power_config=power_config,
            )
        )

    return tuple(states)