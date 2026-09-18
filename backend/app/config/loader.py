import json
from pathlib import Path

from app.config.models import GameRules
from app.config.power_models import PowerConfiguration
from app.config.role_models import RoleConfiguration
from app.config.role_validator import (
    validate_role_configuration,
    validate_role_power_references,
)
from app.config.validator import validate_game_rules


PROJECT_ROOT = Path(__file__).resolve().parents[3]

POWERS_FILE = PROJECT_ROOT / "config" / "powers.json"
RULES_FILE = PROJECT_ROOT / "config" / "game_rules.json"
ROLES_FILE = PROJECT_ROOT / "config" / "roles.json"


class ConfigurationError(Exception):
    """Raised when game configuration is missing or invalid."""


def _load_json_file(file_path: Path) -> dict:
    """Load a JSON configuration file."""

    if not file_path.exists():
        raise ConfigurationError(
            f"Configuration file not found: {file_path}"
        )

    try:
        with file_path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"Invalid JSON in configuration file "
            f"{file_path}: {exc}"
        ) from exc


def load_game_rules() -> GameRules:
    """Load and fully validate the game's rules configuration."""

    raw_rules = _load_json_file(RULES_FILE)

    try:
        rules = GameRules.model_validate(raw_rules)
    except Exception as exc:
        raise ConfigurationError(
            f"Invalid game rules configuration: {exc}"
        ) from exc

    try:
        validate_game_rules(rules)
    except Exception as exc:
        raise ConfigurationError(
            f"Game rules failed domain validation: {exc}"
        ) from exc

    return rules


def load_role_configuration() -> RoleConfiguration:
    """Load and fully validate the role configuration."""

    raw_roles = _load_json_file(ROLES_FILE)

    try:
        role_configuration = RoleConfiguration.model_validate(raw_roles)
    except Exception as exc:
        raise ConfigurationError(
            f"Invalid role configuration: {exc}"
        ) from exc

    try:
        validate_role_configuration(role_configuration)
    except Exception as exc:
        raise ConfigurationError(
            f"Role configuration failed domain validation: {exc}"
        ) from exc

    return role_configuration


def load_power_configuration() -> PowerConfiguration:
    """Load and validate the power configuration."""

    raw_powers = _load_json_file(POWERS_FILE)

    try:
        return PowerConfiguration.model_validate(raw_powers)
    except Exception as exc:
        raise ConfigurationError(
            f"Invalid power configuration: {exc}"
        ) from exc


def validate_configuration_references(
    role_configuration: RoleConfiguration,
    power_configuration: PowerConfiguration,
) -> None:
    """Validate references between role and power configurations."""

    try:
        validate_role_power_references(
            role_configuration,
            power_configuration,
        )
    except Exception as exc:
        raise ConfigurationError(
            f"Role-power reference validation failed: {exc}"
        ) from exc