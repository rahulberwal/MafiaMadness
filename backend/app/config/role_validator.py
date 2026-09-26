from app.config.power_models import PowerConfiguration
from app.config.role_models import RoleConfiguration


class RoleConfigurationValidationError(Exception):
    """Raised when role configuration is internally inconsistent."""


VALID_ALIGNMENTS = {
    "VILLAGER",
    "MAFIA",
    "NEUTRAL",
}

VALID_TEAMS = {
    "VILLAGER",
    "GROUP_MAFIA",
    "MAFIA_OUTSIDER",
    "NEUTRAL",
}

VALID_CATEGORIES = {
    "VILLAGER",
    "MAFIA",
    "MAFIA_OUTSIDER",
    "NEUTRAL",
}

DUPLICABLE_ROLE_IDS = {
    "normal_villager",
    "boom",
}


def validate_role_configuration(config: RoleConfiguration) -> None:
    """Validate cross-field constraints in the role configuration."""

    roles = config.roles
    role_ids = [role.id for role in roles]

    if len(role_ids) != len(set(role_ids)):
        raise RoleConfigurationValidationError(
            "Role IDs must be unique."
        )

    role_map = {role.id: role for role in roles}

    for role in roles:
        if role.alignment not in VALID_ALIGNMENTS:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' has invalid alignment "
                f"'{role.alignment}'."
            )

        if role.team not in VALID_TEAMS:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' has invalid team "
                f"'{role.team}'."
            )

        if role.category not in VALID_CATEGORIES:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' has invalid category "
                f"'{role.category}'."
            )

        if role.category == "VILLAGER":
            if role.alignment != "VILLAGER" or role.team != "VILLAGER":
                raise RoleConfigurationValidationError(
                    f"Villager role '{role.id}' must have "
                    "VILLAGER alignment and VILLAGER team."
                )

        if role.category == "MAFIA":
            if role.alignment != "MAFIA" or role.team != "GROUP_MAFIA":
                raise RoleConfigurationValidationError(
                    f"Group Mafia role '{role.id}' must have "
                    "MAFIA alignment and GROUP_MAFIA team."
                )

        if role.category == "MAFIA_OUTSIDER":
            if (
                role.alignment != "MAFIA"
                or role.team != "MAFIA_OUTSIDER"
            ):
                raise RoleConfigurationValidationError(
                    f"Mafia outsider role '{role.id}' must have "
                    "MAFIA alignment and MAFIA_OUTSIDER team."
                )

        if role.category == "NEUTRAL":
            if role.alignment != "NEUTRAL" or role.team != "NEUTRAL":
                raise RoleConfigurationValidationError(
                    f"Neutral role '{role.id}' must have "
                    "NEUTRAL alignment and NEUTRAL team."
                )

        if role.id in DUPLICABLE_ROLE_IDS and role.unique is not False:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' must have unique=false."
            )

        if role.id not in DUPLICABLE_ROLE_IDS and role.unique is not True:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' must have unique=true."
            )

        overlap = set(role.active_powers) & set(role.passive_powers)

        if overlap:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' contains powers in both "
                f"active and passive lists: {sorted(overlap)}."
            )

    def validate_mode_bucket(
        mode_name: str,
        bucket_name: str,
        bucket_role_ids: list[str],
        allowed_categories: set[str],
    ) -> None:
        if len(bucket_role_ids) != len(set(bucket_role_ids)):
            raise RoleConfigurationValidationError(
                f"Mode '{mode_name}' bucket '{bucket_name}' "
                "contains duplicate role IDs."
            )

        for role_id in bucket_role_ids:
            if role_id not in role_map:
                raise RoleConfigurationValidationError(
                    f"Mode '{mode_name}' bucket '{bucket_name}' "
                    f"references unknown role '{role_id}'."
                )

            role = role_map[role_id]

            if role.category not in allowed_categories:
                raise RoleConfigurationValidationError(
                    f"Role '{role_id}' in mode '{mode_name}' bucket "
                    f"'{bucket_name}' has category '{role.category}', "
                    f"expected one of {sorted(allowed_categories)}."
                )

    def validate_mode(
        mode_name: str,
        villager_roles: list[str],
        mafia_roles: list[str],
        neutral_roles: list[str],
    ) -> None:
        validate_mode_bucket(
            mode_name,
            "villager_roles",
            villager_roles,
            {"VILLAGER"},
        )

        validate_mode_bucket(
            mode_name,
            "mafia_roles",
            mafia_roles,
            {"MAFIA", "MAFIA_OUTSIDER"},
        )

        validate_mode_bucket(
            mode_name,
            "neutral_roles",
            neutral_roles,
            {"NEUTRAL"},
        )

        combined = villager_roles + mafia_roles + neutral_roles

        if len(combined) != len(set(combined)):
            raise RoleConfigurationValidationError(
                f"Mode '{mode_name}' contains a role in more than "
                "one role bucket."
            )

    validate_mode(
        "normal",
        config.modes.normal.villager_roles,
        config.modes.normal.mafia_roles,
        config.modes.normal.neutral_roles,
    )

    validate_mode(
        "turbo",
        config.modes.turbo.villager_roles,
        config.modes.turbo.mafia_roles,
        config.modes.turbo.neutral_roles,
    )

    if config.modes.extended.all_roles is not True:
        raise RoleConfigurationValidationError(
            "Extended mode must have all_roles=true."
        )


def validate_role_power_references(
    role_config: RoleConfiguration,
    power_config: PowerConfiguration,
) -> None:
    """Validate that every role-referenced power exists."""

    available_power_ids = set(power_config.powers)

    for role in role_config.roles:
        referenced_power_ids = set(
            role.active_powers + role.passive_powers
        )

        unknown_power_ids = referenced_power_ids - available_power_ids

        if unknown_power_ids:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' references unknown power(s): "
                f"{sorted(unknown_power_ids)}."
            )

        unknown_override_ids = set(role.power_usage_overrides) - referenced_power_ids
        if unknown_override_ids:
            raise RoleConfigurationValidationError(
                f"Role '{role.id}' has usage overrides for power(s) "
                f"it does not own: {sorted(unknown_override_ids)}."
            )