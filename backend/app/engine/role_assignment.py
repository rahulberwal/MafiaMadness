import random
from dataclasses import dataclass
from typing import Sequence

from app.config.models import GameRules
from app.config.role_models import RoleConfiguration


class RoleAssignmentError(Exception):
    """Raised when a role assignment cannot be completed."""


MAFIA_CATEGORIES = {
    "MAFIA",
    "MAFIA_OUTSIDER",
}


@dataclass(frozen=True)
class RoleAssignmentRequest:
    """Requested composition for automatic role assignment."""

    mafia_count: int
    villager_count: int
    neutral_role_ids: tuple[str, ...] = ()
    mode: str = "normal"


@dataclass(frozen=True)
class AssignedRole:
    """A role assigned to one player."""

    player_id: str
    role_id: str


@dataclass(frozen=True)
class RoleAssignmentResult:
    """Result of a completed role assignment."""

    assignments: tuple[AssignedRole, ...]
    mafia_role_ids: tuple[str, ...]
    villager_role_ids: tuple[str, ...]
    neutral_role_ids: tuple[str, ...]


def _get_mode_roles(
    config: RoleConfiguration,
    mode: str,
) -> tuple[list[str], list[str], list[str]]:
    """Return available Villager, Mafia and Neutral role IDs."""

    if mode == "extended":
        return (
            [
                role.id
                for role in config.roles
                if role.category == "VILLAGER"
            ],
            [
                role.id
                for role in config.roles
                if role.category in MAFIA_CATEGORIES
            ],
            [
                role.id
                for role in config.roles
                if role.category == "NEUTRAL"
            ],
        )

    if mode == "normal":
        selected = config.modes.normal
    elif mode == "turbo":
        selected = config.modes.turbo
    else:
        raise RoleAssignmentError(
            f"Unknown game mode: '{mode}'."
        )

    return (
        selected.villager_roles,
        selected.mafia_roles,
        selected.neutral_roles,
    )


def _role_map(config: RoleConfiguration) -> dict[str, object]:
    """Create a role ID to role definition lookup."""

    return {
        role.id: role
        for role in config.roles
    }


def _validate_count(count: int, label: str) -> None:
    if count <= 0:
        raise RoleAssignmentError(
            f"{label} count must be greater than zero."
        )


def _select_roles(
    available_role_ids: Sequence[str],
    count: int,
    role_map: dict[str, object],
    category_label: str,
) -> list[str]:
    """
    Select roles for automatic assignment.

    Unique roles are selected first without replacement.
    Roles marked as non-unique may fill additional positions.

    Equal probability is used for now. Role weights can be
    introduced later without changing the assignment API.
    """

    if count <= 0:
        return []

    unique_roles = [
        role_id
        for role_id in available_role_ids
        if role_map[role_id].unique
    ]

    duplicable_roles = [
        role_id
        for role_id in available_role_ids
        if not role_map[role_id].unique
    ]

    if count <= len(unique_roles):
        return random.sample(unique_roles, count)

    if not duplicable_roles:
        raise RoleAssignmentError(
            f"Cannot assign {count} {category_label} roles. "
            f"Only {len(unique_roles)} unique roles are available "
            "and no duplicable role is available."
        )

    selected = list(unique_roles)

    remaining = count - len(selected)

    for _ in range(remaining):
        selected.append(random.choice(duplicable_roles))

    random.shuffle(selected)

    return selected


def validate_role_assignment_request(
    request: RoleAssignmentRequest,
    config: RoleConfiguration,
    player_count: int | None = None,
) -> None:
    """Validate an automatic role assignment request."""

    _validate_count(request.mafia_count, "Mafia")
    _validate_count(request.villager_count, "Villager")

    if len(request.neutral_role_ids) != len(
        set(request.neutral_role_ids)
    ):
        raise RoleAssignmentError(
            "Neutral role IDs cannot contain duplicates."
        )

    villager_roles, mafia_roles, neutral_roles = _get_mode_roles(
        config,
        request.mode,
    )

    total_core = request.mafia_count + request.villager_count
    total_players = total_core + len(request.neutral_role_ids)

    if player_count is not None and player_count != total_players:
        raise RoleAssignmentError(
            f"Player count mismatch: {player_count} players were "
            f"provided, but the requested assignment contains "
            f"{total_players} roles."
        )

    if total_players > 40:
        raise RoleAssignmentError(
            "Role assignment cannot exceed the hard maximum of 40 players."
        )

    role_map = _role_map(config)

    mafia_unique_count = sum(
        1
        for role_id in mafia_roles
        if role_map[role_id].unique
    )

    villager_unique_count = sum(
        1
        for role_id in villager_roles
        if role_map[role_id].unique
    )

    mafia_has_duplicate_role = any(
        not role_map[role_id].unique
        for role_id in mafia_roles
    )

    villager_has_duplicate_role = any(
        not role_map[role_id].unique
        for role_id in villager_roles
    )

    if (
        request.mafia_count > mafia_unique_count
        and not mafia_has_duplicate_role
    ):
        raise RoleAssignmentError(
            f"Mode '{request.mode}' cannot provide "
            f"{request.mafia_count} distinct Mafia roles."
        )

    if (
        request.villager_count > villager_unique_count
        and not villager_has_duplicate_role
    ):
        raise RoleAssignmentError(
            f"Mode '{request.mode}' cannot provide "
            f"{request.villager_count} distinct Villager roles."
        )

    for role_id in request.neutral_role_ids:
        if role_id not in role_map:
            raise RoleAssignmentError(
                f"Unknown Neutral role: '{role_id}'."
            )

        role = role_map[role_id]

        if role.category != "NEUTRAL":
            raise RoleAssignmentError(
                f"Role '{role_id}' is not a Neutral role."
            )

        if role_id not in neutral_roles:
            raise RoleAssignmentError(
                f"Neutral role '{role_id}' is not available "
                f"in mode '{request.mode}'."
            )

        if role.unique is True and request.neutral_role_ids.count(
            role_id
        ) > 1:
            raise RoleAssignmentError(
                f"Unique Neutral role '{role_id}' cannot be duplicated."
            )


def assign_roles(
    player_ids: Sequence[str],
    request: RoleAssignmentRequest,
    config: RoleConfiguration,
) -> RoleAssignmentResult:
    """Automatically assign valid roles to players."""

    validate_role_assignment_request(
        request,
        config,
        player_count=len(player_ids),
    )

    if len(player_ids) != len(set(player_ids)):
        raise RoleAssignmentError(
            "Player IDs must be unique."
        )

    villager_roles, mafia_roles, _ = _get_mode_roles(
        config,
        request.mode,
    )

    role_map = _role_map(config)

    selected_mafia = _select_roles(
        mafia_roles,
        request.mafia_count,
        role_map,
        "Mafia",
    )

    selected_villagers = _select_roles(
        villager_roles,
        request.villager_count,
        role_map,
        "Villager",
    )

    selected_neutrals = list(request.neutral_role_ids)

    selected_roles = (
        selected_mafia
        + selected_villagers
        + selected_neutrals
    )

    if len(selected_roles) != len(player_ids):
        raise RoleAssignmentError(
            "Internal assignment error: role count does not "
            "match player count."
        )

    random.shuffle(selected_roles)

    assignments = tuple(
        AssignedRole(
            player_id=player_id,
            role_id=role_id,
        )
        for player_id, role_id in zip(player_ids, selected_roles)
    )

    return RoleAssignmentResult(
        assignments=assignments,
        mafia_role_ids=tuple(selected_mafia),
        villager_role_ids=tuple(selected_villagers),
        neutral_role_ids=tuple(selected_neutrals),
    )


def validate_manual_role_assignment(
    assignments: Sequence[AssignedRole],
    config: RoleConfiguration,
    rules: GameRules,
    mode: str,
    player_ids: Sequence[str] | None = None,
) -> None:
    """
    Validate a manually selected role assignment.

    Manual assignment is strict: a unique role cannot be assigned
    more than once. Duplicable roles may be assigned multiple times.

    Mafia count includes both Group Mafia and Mafia Outsiders.
    Neutral roles are optional and do not count toward the
    Mafia:Villager starting configuration.
    """

    if not assignments:
        raise RoleAssignmentError(
            "Manual role assignment cannot be empty."
        )

    if len(assignments) > rules.player_limits.hard_max_players:
        raise RoleAssignmentError(
            "Role assignment cannot exceed the hard maximum "
            f"of {rules.player_limits.hard_max_players} players."
        )

    assignment_player_ids = [
        assignment.player_id
        for assignment in assignments
    ]

    if len(assignment_player_ids) != len(
        set(assignment_player_ids)
    ):
        raise RoleAssignmentError(
            "Each player can receive only one role."
        )

    if player_ids is not None:
        expected_player_ids = set(player_ids)
        actual_player_ids = set(assignment_player_ids)

        if actual_player_ids != expected_player_ids:
            missing = expected_player_ids - actual_player_ids
            extra = actual_player_ids - expected_player_ids

            if missing:
                raise RoleAssignmentError(
                    "Manual role assignment is missing player(s): "
                    + ", ".join(sorted(missing))
                )

            if extra:
                raise RoleAssignmentError(
                    "Manual role assignment contains unknown player(s): "
                    + ", ".join(sorted(extra))
                )

    villager_roles, mafia_roles, neutral_roles = _get_mode_roles(
        config,
        mode,
    )

    available_role_ids = (
        set(villager_roles)
        | set(mafia_roles)
        | set(neutral_roles)
    )

    role_map = _role_map(config)

    role_counts: dict[str, int] = {}

    for assignment in assignments:
        role_id = assignment.role_id

        if role_id not in role_map:
            raise RoleAssignmentError(
                f"Unknown role: '{role_id}'."
            )

        if role_id not in available_role_ids:
            raise RoleAssignmentError(
                f"Role '{role_id}' is not available "
                f"in mode '{mode}'."
            )

        role_counts[role_id] = role_counts.get(role_id, 0) + 1

        role = role_map[role_id]

        if role.unique and role_counts[role_id] > 1:
            raise RoleAssignmentError(
                f"Role '{role_id}' can only be assigned once."
            )

    mafia_count = sum(
        role_counts.get(role_id, 0)
        for role_id in mafia_roles
    )

    villager_count = sum(
        role_counts.get(role_id, 0)
        for role_id in villager_roles
    )

    neutral_count = sum(
        role_counts.get(role_id, 0)
        for role_id in neutral_roles
    )

    if mafia_count < rules.starting_requirements.minimum_mafia:
        raise RoleAssignmentError(
            "Manual assignment does not contain enough Mafia. "
            f"Minimum required: "
            f"{rules.starting_requirements.minimum_mafia}."
        )

    if villager_count < rules.starting_requirements.minimum_villagers:
        raise RoleAssignmentError(
            "Manual assignment does not contain enough Villagers. "
            f"Minimum required: "
            f"{rules.starting_requirements.minimum_villagers}."
        )

    valid_starting_configuration = any(
        configuration.mafia == mafia_count
        and configuration.villagers == villager_count
        for configuration in rules.starting_configurations
    )

    if not valid_starting_configuration:
        raise RoleAssignmentError(
            "Manual assignment has an invalid Mafia:Villager "
            f"starting configuration: {mafia_count}:{villager_count}."
        )

    if mafia_count + villager_count + neutral_count != len(assignments):
        raise RoleAssignmentError(
            "Internal assignment error: role categories do not "
            "match the number of assignments."
        )


def assign_roles_manually(
    assignments: Sequence[AssignedRole],
    config: RoleConfiguration,
    rules: GameRules,
    mode: str,
    player_ids: Sequence[str] | None = None,
) -> RoleAssignmentResult:
    """
    Create a validated manual role assignment result.

    Unlike automatic assignment, roles are supplied directly by
    the God and are not randomized.
    """

    validate_manual_role_assignment(
        assignments=assignments,
        config=config,
        rules=rules,
        mode=mode,
        player_ids=player_ids,
    )

    role_map = _role_map(config)

    mafia_role_ids = tuple(
        assignment.role_id
        for assignment in assignments
        if role_map[assignment.role_id].category in MAFIA_CATEGORIES
    )

    villager_role_ids = tuple(
        assignment.role_id
        for assignment in assignments
        if role_map[assignment.role_id].category == "VILLAGER"
    )

    neutral_role_ids = tuple(
        assignment.role_id
        for assignment in assignments
        if role_map[assignment.role_id].category == "NEUTRAL"
    )

    return RoleAssignmentResult(
        assignments=tuple(assignments),
        mafia_role_ids=mafia_role_ids,
        villager_role_ids=villager_role_ids,
        neutral_role_ids=neutral_role_ids,
    )