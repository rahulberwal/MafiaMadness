from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.config.power_models import PowerUsage


class PowerStateError(Exception):
    """Raised when a power-state operation is invalid."""


@dataclass(frozen=True)
class PowerUseResult:
    """Result of attempting to consume a power use."""

    power_id: str
    consumed: bool
    uses_remaining: int | None
    reason: str | None = None


def _get_power(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> dict[str, Any]:
    """Return a power entry or raise a clear error."""

    if power_id not in power_state:
        raise PowerStateError(
            f"Power '{power_id}' does not exist in the player's power state."
        )

    power = power_state[power_id]

    if not isinstance(power, dict):
        raise PowerStateError(
            f"Power '{power_id}' has an invalid state."
        )

    return power


def _normalize_usage(power: dict[str, Any]) -> PowerUsage:
    """Convert the stored usage value into PowerUsage."""

    usage = power.get("usage")

    if usage is None:
        raise PowerStateError(
            "Power state is missing the 'usage' field."
        )

    try:
        return PowerUsage(usage)
    except ValueError as exc:
        raise PowerStateError(
            f"Power state contains invalid usage type: '{usage}'."
        ) from exc


def _validate_power_entry(
    power_id: str,
    power: dict[str, Any],
) -> PowerUsage:
    """Validate the structural state of one power."""

    if "enabled" not in power:
        raise PowerStateError(
            f"Power '{power_id}' is missing the 'enabled' field."
        )

    if not isinstance(power["enabled"], bool):
        raise PowerStateError(
            f"Power '{power_id}' has a non-boolean 'enabled' value."
        )

    if "kind" not in power:
        raise PowerStateError(
            f"Power '{power_id}' is missing the 'kind' field."
        )

    if power["kind"] not in {"ACTIVE", "PASSIVE"}:
        raise PowerStateError(
            f"Power '{power_id}' has invalid kind "
            f"'{power['kind']}'."
        )

    usage = _normalize_usage(power)

    uses_remaining = power.get("uses_remaining")

    if usage in {
        PowerUsage.REPEATABLE,
        PowerUsage.PASSIVE,
    }:
        if uses_remaining is not None:
            raise PowerStateError(
                f"Power '{power_id}' must have "
                "'uses_remaining'=None for usage "
                f"'{usage.value}'."
            )

    elif usage in {
        PowerUsage.ONCE,
        PowerUsage.LIMITED,
    }:
        if not isinstance(uses_remaining, int):
            raise PowerStateError(
                f"Power '{power_id}' must have an integer "
                "'uses_remaining' value."
            )

        if uses_remaining < 0:
            raise PowerStateError(
                f"Power '{power_id}' cannot have negative "
                "'uses_remaining'."
            )

    return usage


def validate_power_state(
    power_state: dict[str, dict[str, Any]],
) -> None:
    """
    Validate the complete runtime power state.

    This checks structure and usage consistency but does not
    decide whether a particular game action is legal.
    """

    if not isinstance(power_state, dict):
        raise PowerStateError(
            "Power state must be a dictionary."
        )

    for power_id, power in power_state.items():
        if not isinstance(power_id, str) or not power_id:
            raise PowerStateError(
                "Power state contains an invalid power ID."
            )

        if not isinstance(power, dict):
            raise PowerStateError(
                f"Power '{power_id}' has an invalid state."
            )

        _validate_power_entry(
            power_id=power_id,
            power=power,
        )


def is_power_enabled(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> bool:
    """Return whether a power is currently enabled."""

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    return power["enabled"]


def has_power_uses_remaining(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> bool:
    """
    Return whether the power has an available use.

    Repeatable and passive powers have no finite usage count.
    Passive powers are still not actively usable.
    """

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    usage = _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    if usage in {
        PowerUsage.REPEATABLE,
        PowerUsage.PASSIVE,
    }:
        return True

    return power["uses_remaining"] > 0


def can_use_power(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> tuple[bool, str | None]:
    """
    Determine whether an active power may currently be used.

    This function does not consume a use.
    """

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    usage = _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    if power["kind"] != "ACTIVE":
        return (
            False,
            "Power is passive and cannot be actively used.",
        )

    if not power["enabled"]:
        return (
            False,
            "Power is disabled.",
        )

    if usage in {
        PowerUsage.ONCE,
        PowerUsage.LIMITED,
    } and power["uses_remaining"] <= 0:
        return (
            False,
            "Power has no uses remaining.",
        )

    return True, None


def consume_power_use(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> tuple[dict[str, dict[str, Any]], PowerUseResult]:
    """
    Consume one use of an active power.

    The original dictionary is never mutated.

    A successful consumption returns a new power-state dictionary.
    Failed consumption returns a deep copy of the original state.

    Repeatable powers remain unlimited.
    ONCE powers decrease from 1 to 0.
    LIMITED powers decrease by one.
    PASSIVE powers cannot be consumed.
    """

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    usage = _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    can_use, reason = can_use_power(
        power_state=power_state,
        power_id=power_id,
    )

    if not can_use:
        return (
            deepcopy(power_state),
            PowerUseResult(
                power_id=power_id,
                consumed=False,
                uses_remaining=power.get("uses_remaining"),
                reason=reason,
            ),
        )

    new_power_state = deepcopy(power_state)
    new_power = new_power_state[power_id]

    if usage == PowerUsage.REPEATABLE:
        return (
            new_power_state,
            PowerUseResult(
                power_id=power_id,
                consumed=False,
                uses_remaining=None,
                reason="Repeatable power does not consume a finite use.",
            ),
        )

    if usage == PowerUsage.ONCE:
        new_power["uses_remaining"] = 0

    elif usage == PowerUsage.LIMITED:
        new_power["uses_remaining"] -= 1

    else:
        raise PowerStateError(
            f"Unsupported consumable usage type: '{usage.value}'."
        )

    return (
        new_power_state,
        PowerUseResult(
            power_id=power_id,
            consumed=True,
            uses_remaining=new_power["uses_remaining"],
        ),
    )


def set_power_enabled(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
    enabled: bool,
) -> dict[str, dict[str, Any]]:
    """
    Enable or disable a power without changing its usage state.

    This is intentionally generic so later mechanics such as
    Brainwasher can disable powers without implementing that
    role-specific rule inside this module.
    """

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    new_power_state = deepcopy(power_state)
    new_power_state[power_id]["enabled"] = enabled

    return new_power_state


def disable_all_powers(
    power_state: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """
    Disable every power in a player's power state.

    Usage counts are preserved.

    This will be useful for permanent role/power nullification,
    while role-specific eligibility rules remain outside this module.
    """

    validate_power_state(power_state)

    new_power_state = deepcopy(power_state)

    for power in new_power_state.values():
        power["enabled"] = False

    return new_power_state


def enable_all_powers(
    power_state: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Enable every power without changing its usage state."""

    validate_power_state(power_state)

    new_power_state = deepcopy(power_state)

    for power in new_power_state.values():
        power["enabled"] = True

    return new_power_state


def get_power_uses_remaining(
    power_state: dict[str, dict[str, Any]],
    power_id: str,
) -> int | None:
    """Return the current finite usage count for a power."""

    power = _get_power(
        power_state=power_state,
        power_id=power_id,
    )

    _validate_power_entry(
        power_id=power_id,
        power=power,
    )

    return power["uses_remaining"]