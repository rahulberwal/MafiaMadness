from dataclasses import dataclass
from typing import Any

from app.config.power_models import PowerUsage
from app.config.role_models import RoleConfiguration
from app.engine.enums import ActionKind, Phase
from app.engine.power_state import can_use_power
from app.engine.types import ActionIntent


class ActionValidationError(Exception):
    """Raised when an action cannot be validated."""


@dataclass(frozen=True)
class ActionValidationResult:
    """Result of validating one action intent."""

    valid: bool
    actor_id: str
    action_kind: ActionKind
    power_id: str | None = None
    target_ids: tuple[str, ...] = ()
    reason: str | None = None
    hidden_target_restriction: bool = False


@dataclass(frozen=True)
class ValidationPlayer:
    """
    Minimal player state required by generic action validation.

    This intentionally avoids depending directly on the SQLAlchemy
    GamePlayer model so the engine can be tested independently.
    """

    player_id: str
    alive: bool
    in_game: bool
    connection_state: str
    current_role: str | None
    powers: dict[str, dict[str, Any]]
    action_history: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ValidationContext:
    """Game state required for generic action validation."""

    phase: Phase
    round_number: int
    round_zero_powers_enabled: bool
    players: dict[str, ValidationPlayer]


def _invalid(
    intent: ActionIntent,
    reason: str,
    *,
    hidden_target_restriction: bool = False,
) -> ActionValidationResult:
    """Create a failed validation result."""

    return ActionValidationResult(
        valid=False,
        actor_id=intent.actor_id,
        action_kind=intent.action_kind,
        power_id=intent.power_id,
        target_ids=intent.target_ids,
        reason=reason,
        hidden_target_restriction=hidden_target_restriction,
    )


def _valid(
    intent: ActionIntent,
) -> ActionValidationResult:
    """Create a successful validation result."""

    return ActionValidationResult(
        valid=True,
        actor_id=intent.actor_id,
        action_kind=intent.action_kind,
        power_id=intent.power_id,
        target_ids=intent.target_ids,
    )


def _get_actor(
    intent: ActionIntent,
    context: ValidationContext,
) -> ValidationPlayer | None:
    """Return the actor if present."""

    return context.players.get(intent.actor_id)


def _validate_actor(
    intent: ActionIntent,
    context: ValidationContext,
) -> ActionValidationResult | None:
    """Validate actor existence and basic state."""

    actor = _get_actor(intent, context)

    if actor is None:
        return _invalid(
            intent,
            "Actor does not exist in this game.",
        )

    if not actor.in_game:
        return _invalid(
            intent,
            "Actor is no longer in the game.",
        )

    if actor.connection_state == "DISCONNECTED":
        return _invalid(
            intent,
            "Disconnected players cannot submit actions.",
        )

    if not actor.alive:
        return _invalid(
            intent,
            "Dead players cannot submit actions.",
        )

    return None


def _validate_target_existence(
    intent: ActionIntent,
    context: ValidationContext,
) -> ActionValidationResult | None:
    """Validate that every supplied target exists."""

    for target_id in intent.target_ids:
        if target_id not in context.players:
            return _invalid(
                intent,
                f"Target '{target_id}' does not exist in this game.",
            )

    return None


def _validate_target_state(
    intent: ActionIntent,
    context: ValidationContext,
) -> ActionValidationResult | None:
    """Validate target state, allowing explicitly dead-target powers."""
    allows_dead_target = (
        (intent.action_kind == ActionKind.NIGHT_POWER and intent.power_id in DEAD_TARGET_NIGHT_POWERS)
        or (intent.action_kind == ActionKind.DAY_POWER and intent.power_id == "resurrect")
    )

    for target_id in intent.target_ids:
        target = context.players[target_id]

        if not target.in_game:
            return _invalid(
                intent,
                f"Target '{target_id}' is no longer in the game.",
            )

        if not target.alive and not allows_dead_target:
            return _invalid(
                intent,
                f"Target '{target_id}' is not alive.",
            )

    return None

def _validate_power_reference(
    intent: ActionIntent,
    actor: ValidationPlayer,
) -> ActionValidationResult | None:
    """Validate that a power action references a power."""

    if intent.power_id is None:
        return _invalid(
            intent,
            "A power action requires a power ID.",
        )

    if intent.power_id not in actor.powers:
        return _invalid(
            intent,
            f"Actor does not have power '{intent.power_id}'.",
        )

    return None


def _validate_power_available(
    intent: ActionIntent,
    actor: ValidationPlayer,
) -> ActionValidationResult | None:
    """Validate that an active power is currently usable."""

    if intent.power_id is None:
        return _invalid(
            intent,
            "A power action requires a power ID.",
        )

    try:
        usable, reason = can_use_power(
            power_state=actor.powers,
            power_id=intent.power_id,
        )
    except Exception as exc:
        return _invalid(
            intent,
            f"Invalid power state: {exc}",
        )

    if not usable:
        return _invalid(
            intent,
            reason or "Power cannot currently be used.",
        )

    return None


def _validate_phase_for_power(
    intent: ActionIntent,
    context: ValidationContext,
) -> ActionValidationResult | None:
    """Validate generic phase requirements for a night power."""

    if intent.action_kind == ActionKind.NIGHT_POWER:
        if context.phase != Phase.NIGHT:
            return _invalid(
                intent,
                "Night powers can only be used during NIGHT.",
            )

        if (
            context.round_number == 0
            and not context.round_zero_powers_enabled
        ):
            return _invalid(
                intent,
                "Night powers are disabled during Round 0.",
            )

    elif intent.action_kind == ActionKind.DAY_POWER:
        if context.phase != Phase.DAY:
            return _invalid(
                intent,
                "Day powers can only be used during DAY.",
            )

    return None


def _validate_power_kind(
    intent: ActionIntent,
    actor: ValidationPlayer,
) -> ActionValidationResult | None:
    """Ensure NIGHT_POWER references an active power."""

    if intent.action_kind not in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}:
        return None

    if intent.power_id is None:
        return _invalid(
            intent,
            "A night power requires a power ID.",
        )

    power = actor.powers.get(intent.power_id)

    if power is None:
        return _invalid(
            intent,
            f"Actor does not have power '{intent.power_id}'.",
        )

    if power.get("kind") != "ACTIVE":
        return _invalid(
            intent,
            f"Power '{intent.power_id}' is not an active power.",
        )

    return None


def _validate_target_count(
    intent: ActionIntent,
) -> ActionValidationResult | None:
    """
    Validate basic target-count rules.

    Role-specific target counts are intentionally handled later.

    Generic rules:
    - NIGHT_POWER requires at least one target.
    - GROUP_MAFIA_KILL requires exactly one target.
    - KING_ELIMINATION requires exactly one target.
    - SUICIDE_BOMBER requires exactly one target.
    - DAY_VOTE is allowed to carry one or more targets because the
      game's voting rules permit multiple votes.
    """

    target_count = len(intent.target_ids)

    if intent.action_kind in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}:
        if intent.action_kind == ActionKind.NIGHT_POWER and intent.power_id in TARGETLESS_NIGHT_POWERS:
            if target_count != 0:
                return _invalid(
                    intent,
                    f"Power '{intent.power_id}' does not take player targets.",
                )
        elif target_count == 0:
            return _invalid(
                intent,
                "Night powers require at least one target.",
            )

    elif intent.action_kind in {
        ActionKind.GROUP_MAFIA_KILL,
        ActionKind.KING_ELIMINATION,
        ActionKind.SUICIDE_BOMBER,
    }:
        if target_count != 1:
            return _invalid(
                intent,
                f"{intent.action_kind.value} requires exactly one target.",
            )

    elif intent.action_kind == ActionKind.DAY_VOTE:
        if target_count == 0:
            return _invalid(
                intent,
                "A vote requires at least one target.",
            )

    return None


def _validate_duplicate_targets(
    intent: ActionIntent,
) -> ActionValidationResult | None:
    """Prevent accidental duplicate target IDs."""

    if len(intent.target_ids) != len(set(intent.target_ids)):
        return _invalid(
            intent,
            "An action cannot contain duplicate target IDs.",
        )

    return None


def _validate_self_targeting(
    intent: ActionIntent,
    context: ValidationContext,
) -> ActionValidationResult | None:
    """
    Apply only the generic self-targeting restriction.

    Self-targeting is allowed by default at this generic layer.
    Specific powers may prohibit it later.
    """

    if intent.action_kind in {
        ActionKind.GROUP_MAFIA_KILL,
        ActionKind.KING_ELIMINATION,
        ActionKind.SUICIDE_BOMBER,
    }:
        if intent.actor_id in intent.target_ids:
            return _invalid(
                intent,
                "This action cannot target its own actor.",
            )

    return None


def _validate_power_usage_state(
    intent: ActionIntent,
    actor: ValidationPlayer,
) -> ActionValidationResult | None:
    """Validate usage metadata before an action reaches resolution."""

    if intent.action_kind not in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}:
        return None

    if intent.power_id is None:
        return _invalid(
            intent,
            "A power action requires a power ID.",
        )

    power = actor.powers.get(intent.power_id)

    if power is None:
        return _invalid(
            intent,
            f"Actor does not have power '{intent.power_id}'.",
        )

    usage = power.get("usage")

    if usage is None:
        return _invalid(
            intent,
            f"Power '{intent.power_id}' is missing usage information.",
        )

    try:
        usage_type = PowerUsage(usage)
    except ValueError:
        return _invalid(
            intent,
            f"Power '{intent.power_id}' has invalid usage '{usage}'.",
        )

    uses_remaining = power.get("uses_remaining")

    if usage_type in {
        PowerUsage.ONCE,
        PowerUsage.LIMITED,
    }:
        if not isinstance(uses_remaining, int):
            return _invalid(
                intent,
                f"Power '{intent.power_id}' has invalid usage state.",
            )

        if uses_remaining <= 0:
            return _invalid(
                intent,
                f"Power '{intent.power_id}' has no uses remaining.",
            )

    return None



DEAD_TARGET_NIGHT_POWERS = {
    "resurrect",
    "copy_dead_villager",
    "copy_dead_group_mafia",
    "inspect_dead_role",
}

TARGETLESS_NIGHT_POWERS = {
    "dead_role_request",
    "silence_day",
    "fake_role_reveal",
}

# Powers that are active in the catalogue but are not nighttime powers.
# Thief and Parasite may only steal/control an active NIGHT power.
NON_NIGHT_ACTIVE_POWERS = {
    "king_elimination",
    "suicide_bomber",
    "reveal_role",
    "resurrect",
    "replace_final_vote_slot",
}

# King/Joker are handled as special no-target-death cases during daytime
# interruption resolution. They are intentionally targetable so the Suicide
# Bomber still consumes its one use and dies alone.

BRAINWASH_FORBIDDEN_ROLES = {
    "cop",
    "king",
    "rogue",
    "granny",
    "joker",
}

ROLE_SPECIFIC_ACTION_ROLES = {
    ActionKind.KING_ELIMINATION: "king",
    ActionKind.SUICIDE_BOMBER: "suicide_bomber",
}


def _role_definition_map(role_config: RoleConfiguration) -> dict[str, Any]:
    """Create a current-role ID to role definition lookup."""
    return {role.id: role for role in role_config.roles}


def _validate_current_role(
    intent: ActionIntent,
    actor: ValidationPlayer,
    role_config: RoleConfiguration | None,
) -> ActionValidationResult | None:
    """Validate deterministic role/action ownership rules."""
    if role_config is None:
        return None

    if actor.current_role is None:
        return _invalid(intent, "Actor does not have a current role.")

    role = _role_definition_map(role_config).get(actor.current_role)
    if role is None:
        return _invalid(
            intent,
            f"Actor has unknown current role '{actor.current_role}'.",
        )

    required_role = ROLE_SPECIFIC_ACTION_ROLES.get(intent.action_kind)
    if required_role is not None and actor.current_role != required_role:
        return _invalid(
            intent,
            f"Role '{actor.current_role}' cannot use action "
            f"'{intent.action_kind.value}'.",
        )

    if intent.action_kind == ActionKind.GROUP_MAFIA_KILL:
        if role.team != "GROUP_MAFIA":
            return _invalid(
                intent,
                "Only Group Mafia roles can submit the Mafia group kill.",
            )

    if intent.action_kind in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}:
        if intent.power_id is None:
            return _invalid(
                intent,
                "A power action requires a power ID.",
            )

        if intent.power_id not in actor.powers:
            return _invalid(
                intent,
                f"Actor does not have power '{intent.power_id}'.",
            )

        if (
            intent.power_id not in set(role.active_powers)
            and intent.power_id != "gun_kill"
        ):
            return _invalid(
                intent,
                f"Role '{actor.current_role}' does not own active power "
                f"'{intent.power_id}'.",
            )

        if intent.action_kind == ActionKind.DAY_POWER and intent.power_id not in {"reveal_role", "resurrect"}:
            return _invalid(
                intent,
                f"Day power '{intent.power_id}' is not supported.",
            )

    return None


def _validate_power_specific_targets(
    intent: ActionIntent,
    context: ValidationContext,
    role_config: RoleConfiguration | None,
) -> ActionValidationResult | None:
    """Validate deterministic target restrictions before resolution."""

    if (
        intent.action_kind not in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}
        and intent.action_kind != ActionKind.SUICIDE_BOMBER
    ):
        return None

    targets = [context.players[target_id] for target_id in intent.target_ids]
    role_map = _role_definition_map(role_config) if role_config is not None else {}

    if intent.action_kind == ActionKind.SUICIDE_BOMBER:
        # King/Joker and players protected during the previous night are
        # handled by the daytime interruption application layer. The action
        # itself remains valid so the Bomber's one-time power is consumed and
        # the Bomber dies even when the target is immune.
        return None

    if intent.power_id is None:
        return None

    if intent.power_id == "brainwash":
        for target in targets:
            target_definition = role_map.get(target.current_role)
            if (
                target.current_role in BRAINWASH_FORBIDDEN_ROLES
                or (target_definition is not None and target_definition.team == "GROUP_MAFIA")
            ):
                return _invalid(
                    intent,
                    "This action has no effect on that target.",
                    hidden_target_restriction=True,
                )

    if intent.power_id in {"steal_power", "control_power"}:
        if len(targets) != 1:
            return _invalid(
                intent,
                f"{intent.power_id} requires exactly one power-owner target.",
            )

        target_id = intent.target_ids[0]
        if target_id == intent.actor_id:
            return _invalid(
                intent,
                f"{intent.power_id} cannot target its own actor.",
            )

        selected_key = (
            "stolen_power_id"
            if intent.power_id == "steal_power"
            else "controlled_power_id"
        )
        selected_power_id = intent.metadata.get(selected_key)
        if not isinstance(selected_power_id, str) or not selected_power_id:
            return _invalid(
                intent,
                f"{intent.power_id} requires metadata field '{selected_key}'.",
            )

        target_power = targets[0].__dict__.get("powers", {}).get(selected_power_id)
        if target_power is None:
            return _invalid(
                intent,
                f"Target does not have active power '{selected_power_id}'.",
            )

        if target_power.get("kind") != "ACTIVE":
            return _invalid(
                intent,
                f"Power '{selected_power_id}' is passive and cannot be "
                f"{'stolen' if intent.power_id == 'steal_power' else 'controlled'}.",
            )

        if selected_power_id in NON_NIGHT_ACTIVE_POWERS:
            return _invalid(
                intent,
                f"Power '{selected_power_id}' is not a nighttime power.",
            )

        if not isinstance(target_power.get("enabled"), bool) or not target_power.get("enabled"):
            return _invalid(
                intent,
                f"Power '{selected_power_id}' is not currently enabled.",
            )

        usage = target_power.get("usage")
        if usage in {"ONCE", "LIMITED"} and (
            not isinstance(target_power.get("uses_remaining"), int)
            or target_power.get("uses_remaining", 0) <= 0
        ):
            return _invalid(
                intent,
                f"Power '{selected_power_id}' has no uses remaining.",
            )

        # The controlled/stolen power may need its own player targets.
        # They are supplied separately in metadata so the owner target is
        # not confused with the power's destination.
        selected_targets = intent.metadata.get(
            "stolen_target_ids" if intent.power_id == "steal_power"
            else "controlled_target_ids"
        )
        if selected_targets is None:
            selected_targets = []
        if not isinstance(selected_targets, list) or not all(
            isinstance(value, str) and value for value in selected_targets
        ):
            return _invalid(
                intent,
                "Borrowed power target IDs must be a list of player IDs.",
            )

        for selected_target_id in selected_targets:
            selected_target = context.players.get(selected_target_id)
            if selected_target is None:
                return _invalid(
                    intent,
                    f"Borrowed power target '{selected_target_id}' does not exist.",
                )
            if not selected_target.in_game:
                return _invalid(
                    intent,
                    f"Borrowed power target '{selected_target_id}' is no longer in the game.",
                )

    if intent.power_id == "restrict_day_candidates":
        if len(targets) != 2:
            return _invalid(
                intent,
                "Pollster must select exactly two players.",
            )

    if intent.power_id == "protect_from_voteout":
        if len(targets) != 1:
            return _invalid(
                intent,
                "Lawyer must select exactly one player.",
            )

    if intent.power_id == "protect":
        actor = context.players[intent.actor_id]
        if actor.current_role == "secret_service":
            if intent.actor_id in intent.target_ids:
                return _invalid(
                    intent,
                    f"{actor.current_role} must protect another player.",
                )

    if intent.power_id == "role_block":
        actor = context.players[intent.actor_id]
        if actor.current_role == "alcoholic":
            previous_round = int(context.round_number) - 1
            previous_targets = {
                target_id
                for entry in (actor.action_history or [])
                if isinstance(entry, dict)
                and entry.get("phase") == "NIGHT"
                and entry.get("round_number") == previous_round
                and entry.get("power_id") == "role_block"
                for target_id in (entry.get("target_ids") or [])
                if isinstance(target_id, str)
            }
            if previous_targets.intersection(intent.target_ids):
                return _invalid(
                    intent,
                    "Alcoholic cannot target the same player on consecutive nights.",
                )

        for target in targets:
            if target.current_role in {"joker", "king"}:
                return _invalid(
                    intent,
                    "This action has no effect on that target.",
                    hidden_target_restriction=True,
                )

    if intent.power_id == "give_gun":
        for target in targets:
            if target.current_role is None:
                return _invalid(intent, "Gun recipient must have a current role.")

    if intent.power_id == "gun_kill":
        if len(targets) != 1:
            return _invalid(intent, "Gun kill requires exactly one target.")

    if intent.power_id == "assassin_kill":
        for target in targets:
            target_definition = role_map.get(target.current_role)
            if target_definition is not None and target_definition.team == "GROUP_MAFIA":
                return _invalid(
                    intent,
                    "Assassin cannot target a Group Mafia player.",
                )

    if intent.power_id in {
        "jack_kill",
        "sergeant_kill",
        "crusader_kill",
        "assassin_kill",
        "gun_kill",
    }:
        for target in targets:
            if target.current_role == "joker":
                return _invalid(
                    intent,
                    "This action has no effect on that target.",
                    hidden_target_restriction=True,
                )

    if intent.power_id == "protect_from_voteout":
        actor = context.players[intent.actor_id]
        # The application state stores the round in actor status so the
        # repeatable power still obeys the once-per-round rule.
        # ValidationPlayer intentionally carries no status field, so this
        # check is performed by the resolver when the action is resolved.

    return None

def _validate_role_specific_rules(
    intent: ActionIntent,
    context: ValidationContext,
    role_config: RoleConfiguration | None,
) -> ActionValidationResult | None:
    """Apply rules that are deterministic from current game state."""
    role_error = _validate_current_role(
        intent=intent,
        actor=context.players[intent.actor_id],
        role_config=role_config,
    )
    if role_error is not None:
        return role_error

    return _validate_power_specific_targets(
        intent=intent,
        context=context,
        role_config=role_config,
    )

def validate_action(
    intent: ActionIntent,
    context: ValidationContext,
    role_config: RoleConfiguration | None = None,
) -> ActionValidationResult:
    """
    Validate a submitted action intent.

    This function performs generic validation first, followed by deterministic
    role/power validation when a role configuration is supplied.

    It does NOT:
    - resolve the action,
    - consume power uses,
    - apply redirects,
    - apply blocks,
    - determine protection,
    - kill players,
    - resolve role-dependent interactions,
    - declare victory.

    Those responsibilities belong to later engine layers.
    """

    actor_error = _validate_actor(
        intent=intent,
        context=context,
    )

    if actor_error is not None:
        return actor_error

    actor = context.players[intent.actor_id]

    target_error = _validate_target_existence(
        intent=intent,
        context=context,
    )

    if target_error is not None:
        return target_error

    target_state_error = _validate_target_state(
        intent=intent,
        context=context,
    )

    if target_state_error is not None:
        return target_state_error

    phase_error = _validate_phase_for_power(
        intent=intent,
        context=context,
    )

    if phase_error is not None:
        return phase_error

    target_count_error = _validate_target_count(
        intent=intent,
    )

    if target_count_error is not None:
        return target_count_error

    duplicate_target_error = _validate_duplicate_targets(
        intent=intent,
    )

    if duplicate_target_error is not None:
        return duplicate_target_error

    self_target_error = _validate_self_targeting(
        intent=intent,
        context=context,
    )

    if self_target_error is not None:
        return self_target_error

    if intent.action_kind in {ActionKind.NIGHT_POWER, ActionKind.DAY_POWER}:
        power_reference_error = _validate_power_reference(
            intent=intent,
            actor=actor,
        )

        if power_reference_error is not None:
            return power_reference_error

        power_kind_error = _validate_power_kind(
            intent=intent,
            actor=actor,
        )

        if power_kind_error is not None:
            return power_kind_error

        power_available_error = _validate_power_available(
            intent=intent,
            actor=actor,
        )

        if power_available_error is not None:
            return power_available_error

        usage_state_error = _validate_power_usage_state(
            intent=intent,
            actor=actor,
        )

        if usage_state_error is not None:
            return usage_state_error

    elif intent.action_kind == ActionKind.DAY_VOTE:
        if context.phase != Phase.DAY:
            return _invalid(
                intent,
                "Day votes can only be submitted during DAY.",
            )

    elif intent.action_kind == ActionKind.DAY_POWER:
        if context.phase != Phase.DAY:
            return _invalid(
                intent,
                "Day powers can only be used during DAY.",
            )

    elif intent.action_kind == ActionKind.KING_ELIMINATION:
        if context.phase != Phase.DAY:
            return _invalid(
                intent,
                "King elimination can only be used during DAY.",
            )

        if (
            context.round_number == 0
            and not context.round_zero_powers_enabled
        ):
            return _invalid(
                intent,
                "Powers are disabled during Round 0.",
            )

    elif intent.action_kind == ActionKind.SUICIDE_BOMBER:
        if context.phase != Phase.DAY:
            return _invalid(
                intent,
                "Suicide Bomber can only be used during DAY.",
            )

        if (
            context.round_number == 0
            and not context.round_zero_powers_enabled
        ):
            return _invalid(
                intent,
                "Powers are disabled during Round 0.",
            )

    elif intent.action_kind == ActionKind.GROUP_MAFIA_KILL:
        if context.phase != Phase.NIGHT:
            return _invalid(
                intent,
                "The Mafia group kill can only be submitted during NIGHT.",
            )

    role_specific_error = _validate_role_specific_rules(
        intent=intent,
        context=context,
        role_config=role_config,
    )

    if role_specific_error is not None:
        return role_specific_error

    return _valid(intent)