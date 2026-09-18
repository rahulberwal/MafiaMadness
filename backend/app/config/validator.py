from app.config.models import GameRules


class ConfigurationValidationError(Exception):
    """Raised when game rules are internally inconsistent."""


def validate_game_rules(rules: GameRules) -> None:
    """Validate cross-field game-rule constraints."""

    player_limits = rules.player_limits
    requirements = rules.starting_requirements
    victory = rules.victory

    if player_limits.standard_core_max_players > player_limits.hard_max_players:
        raise ConfigurationValidationError(
            "standard_core_max_players cannot exceed hard_max_players."
        )

    if requirements.minimum_mafia <= 0:
        raise ConfigurationValidationError(
            "minimum_mafia must be greater than zero."
        )

    if requirements.minimum_villagers <= 0:
        raise ConfigurationValidationError(
            "minimum_villagers must be greater than zero."
        )

    for config in rules.starting_configurations:
        core_players = config.mafia + config.villagers

        if config.mafia < requirements.minimum_mafia:
            raise ConfigurationValidationError(
                f"Starting configuration {config.mafia}:{config.villagers} "
                f"has fewer than the minimum Mafia requirement."
            )

        if config.villagers < requirements.minimum_villagers:
            raise ConfigurationValidationError(
                f"Starting configuration {config.mafia}:{config.villagers} "
                f"has fewer than the minimum Villager requirement."
            )

        if core_players > player_limits.hard_max_players:
            raise ConfigurationValidationError(
                f"Starting configuration {config.mafia}:{config.villagers} "
                f"exceeds the hard player limit."
            )

        if core_players > player_limits.standard_core_max_players:
            raise ConfigurationValidationError(
                f"Starting configuration {config.mafia}:{config.villagers} "
                f"exceeds the standard core player limit."
            )

    if (
        victory.small_game_check_threshold
        >= victory.large_game_check_threshold
    ):
        raise ConfigurationValidationError(
            "small_game_check_threshold must be lower than "
            "large_game_check_threshold."
        )

    if (
        victory.small_game_starting_core_threshold
        <= victory.small_game_check_threshold
    ):
        raise ConfigurationValidationError(
            "small_game_starting_core_threshold must be greater than "
            "small_game_check_threshold."
        )

    if victory.mafia_ratio_villagers_per_effective_mafia <= 0:
        raise ConfigurationValidationError(
            "mafia_ratio_villagers_per_effective_mafia must be greater than zero."
        )