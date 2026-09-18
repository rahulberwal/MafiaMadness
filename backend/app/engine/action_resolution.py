from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable

from app.config.role_models import RoleConfiguration
from app.engine.action_validation import (
    ActionValidationResult,
    ValidationContext,
    validate_action,
)
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.power_state import consume_power_use
from app.engine.types import ActionIntent, ResolutionResult


class ActionResolutionError(Exception):
    """Raised when an action cannot be resolved safely."""


@dataclass(frozen=True)
class ResolutionContext:
    """
    Runtime context supplied to the action resolver.

    This is deliberately independent of the database layer. The
    resolver works on an engine representation of the current game.
    """

    validation_context: ValidationContext
    player_states: dict[str, dict[str, Any]]
    role_config: RoleConfiguration | None = None


@dataclass(frozen=True)
class ResolutionEffect:
    """
    Description of an effect produced by resolving an action.

    The resolver does not directly persist these effects yet.
    Later layers will translate them into state changes and events.
    """

    effect_type: str
    actor_id: str
    target_ids: tuple[str, ...] = ()
    data: dict[str, Any] | None = None


@dataclass(frozen=True)
class ActionResolution:
    """
    Complete result of resolving one action.

    Effects are declarative at this stage. The death queue,
    transformation system, event log, and persistence layer will
    consume them later.
    """

    result: ResolutionResult
    effects: tuple[ResolutionEffect, ...] = ()
    updated_player_states: dict[str, dict[str, Any]] | None = None


ResolutionHandler = Callable[
    [ActionIntent, ResolutionContext],
    ActionResolution,
]


def _build_result(
    intent: ActionIntent,
    outcome: ResolutionOutcome,
    *,
    successful_targets: tuple[str, ...] = (),
    blocked_targets: tuple[str, ...] = (),
    message: str | None = None,
) -> ResolutionResult:
    """Create the standard resolution result object."""

    return ResolutionResult(
        outcome=outcome,
        actor_id=intent.actor_id,
        action_kind=intent.action_kind,
        power_id=intent.power_id,
        target_ids=intent.target_ids,
        successful_targets=successful_targets,
        blocked_targets=blocked_targets,
        message=message,
    )


def _failed_resolution(
    intent: ActionIntent,
    reason: str,
    outcome: ResolutionOutcome = ResolutionOutcome.INVALID,
) -> ActionResolution:
    """Create a resolution containing no effects."""

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=outcome,
            message=reason,
        ),
        effects=(),
        updated_player_states=None,
    )


def _resolve_night_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Resolve the generic framework for a night power.

    Actual role/power behavior is intentionally not implemented here.
    A registered power handler will eventually replace this placeholder.
    """

    if intent.power_id is None:
        return _failed_resolution(
            intent,
            "Night power resolution requires a power ID.",
        )

    actor_state = context.player_states.get(intent.actor_id)

    if actor_state is None:
        return _failed_resolution(
            intent,
            "Actor state is missing.",
        )

    powers = actor_state.get("powers")

    if not isinstance(powers, dict):
        return _failed_resolution(
            intent,
            "Actor power state is missing or invalid.",
        )

    try:
        updated_powers, use_result = consume_power_use(
            power_state=powers,
            power_id=intent.power_id,
        )
    except Exception as exc:
        return _failed_resolution(
            intent,
            f"Power could not be consumed: {exc}",
        )

    if not use_result.consumed:
        return _failed_resolution(
            intent,
            use_result.reason or "Power was not consumed.",
            outcome=ResolutionOutcome.NO_EFFECT,
        )

    updated_player_states = deepcopy(context.player_states)

    updated_player_states[intent.actor_id]["powers"] = updated_powers

    effect = ResolutionEffect(
        effect_type="POWER_EXECUTED",
        actor_id=intent.actor_id,
        target_ids=intent.target_ids,
        data={
            "power_id": intent.power_id,
        },
    )

    result = _build_result(
        intent=intent,
        outcome=ResolutionOutcome.SUCCESS,
        successful_targets=intent.target_ids,
        message="Power execution accepted by the generic resolution framework.",
    )

    return ActionResolution(
        result=result,
        effects=(effect,),
        updated_player_states=updated_player_states,
    )


def _resolve_group_mafia_kill(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Create the generic Group Mafia kill effect.

    Target legality, Mafia voting, protections, Granny, Bodyguard,
    LuckyGuard, Jester, Rogue, Converter, and death resolution are
    deliberately handled by later systems.
    """

    if len(intent.target_ids) != 1:
        return _failed_resolution(
            intent,
            "Group Mafia kill requires exactly one target.",
        )

    target_id = intent.target_ids[0]

    effect = ResolutionEffect(
        effect_type="GROUP_MAFIA_KILL_ATTEMPT",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "cause": "NIGHT_KILL",
        },
    )

    result = _build_result(
        intent=intent,
        outcome=ResolutionOutcome.SUCCESS,
        successful_targets=(target_id,),
        message="Group Mafia kill attempt accepted.",
    )

    return ActionResolution(
        result=result,
        effects=(effect,),
        updated_player_states=None,
    )


def _resolve_day_vote(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Record acceptance of a daytime vote.

    Vote counting and Top Group construction belong to the voting
    engine, not the action resolver.
    """

    effect = ResolutionEffect(
        effect_type="DAY_VOTE_SUBMITTED",
        actor_id=intent.actor_id,
        target_ids=intent.target_ids,
    )

    result = _build_result(
        intent=intent,
        outcome=ResolutionOutcome.SUCCESS,
        successful_targets=intent.target_ids,
        message="Day vote accepted.",
    )

    return ActionResolution(
        result=result,
        effects=(effect,),
        updated_player_states=None,
    )


def _resolve_king_elimination(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Create a King elimination effect.

    Whether the actor is actually King and whether the King power
    is currently available will be enforced by the role-specific
    validation layer added later.
    """

    target_id = intent.target_ids[0]

    effect = ResolutionEffect(
        effect_type="KING_ELIMINATION",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "cause": "KING_ELIMINATION",
        },
    )

    result = _build_result(
        intent=intent,
        outcome=ResolutionOutcome.SUCCESS,
        successful_targets=(target_id,),
        message="King elimination accepted.",
    )

    return ActionResolution(
        result=result,
        effects=(effect,),
        updated_player_states=None,
    )


def _resolve_suicide_bomber(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Create a Suicide Bomber activation effect.

    The actual irreversible kill chain is handled by the death/event
    system later.
    """

    target_id = intent.target_ids[0]

    effect = ResolutionEffect(
        effect_type="SUICIDE_BOMBER_ACTIVATED",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "cause": "SUICIDE_BOMBER",
        },
    )

    result = _build_result(
        intent=intent,
        outcome=ResolutionOutcome.SUCCESS,
        successful_targets=(target_id,),
        message="Suicide Bomber activation accepted.",
    )

    return ActionResolution(
        result=result,
        effects=(effect,),
        updated_player_states=None,
    )


def _resolve_action_kind_without_handler(
    intent: ActionIntent,
) -> ActionResolution:
    """Reject an action kind that has no registered handler."""

    return _failed_resolution(
        intent,
        f"No resolution handler is registered for "
        f"action kind '{intent.action_kind.value}'.",
        outcome=ResolutionOutcome.INVALID,
    )


class ActionResolver:
    """
    Central dispatcher for action resolution.

    Power-specific behavior is registered separately rather than
    encoded as a giant chain of role checks.

    This is the architectural boundary that will later allow powers
    such as Bus Driver, Brainwasher, Alcoholic, Thief, Parasite,
    protection, investigations, killing, and transformations to be
    implemented independently.
    """

    def __init__(self) -> None:
        self._handlers: dict[ActionKind, ResolutionHandler] = {
            ActionKind.NIGHT_POWER: _resolve_night_power,
            ActionKind.GROUP_MAFIA_KILL: _resolve_group_mafia_kill,
            ActionKind.DAY_VOTE: _resolve_day_vote,
            ActionKind.KING_ELIMINATION: _resolve_king_elimination,
            ActionKind.SUICIDE_BOMBER: _resolve_suicide_bomber,
        }

    def register_handler(
        self,
        action_kind: ActionKind,
        handler: ResolutionHandler,
    ) -> None:
        """Register or replace a handler for an action kind."""

        self._handlers[action_kind] = handler

    def get_handler(
        self,
        action_kind: ActionKind,
    ) -> ResolutionHandler | None:
        """Return the handler registered for an action kind."""

        return self._handlers.get(action_kind)

    def resolve(
        self,
        intent: ActionIntent,
        context: ResolutionContext,
    ) -> ActionResolution:
        """
        Validate and resolve one action.

        Validation always occurs before the handler is executed.
        Invalid actions therefore cannot consume powers or produce
        effects.
        """

        validation: ActionValidationResult = validate_action(
            intent=intent,
            context=context.validation_context,
            role_config=context.role_config,
        )

        if not validation.valid:
            return _failed_resolution(
                intent,
                validation.reason or "Action validation failed.",
                outcome=ResolutionOutcome.INVALID,
            )

        handler = self.get_handler(intent.action_kind)

        if handler is None:
            return _resolve_action_kind_without_handler(intent)

        return handler(
            intent,
            context,
        )