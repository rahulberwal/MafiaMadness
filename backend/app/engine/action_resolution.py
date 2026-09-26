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
from app.engine.power_state import consume_power_use, disable_all_powers
from app.engine.types import ActionIntent, ResolutionResult
from app.engine.player_history import merge_inherited_action_history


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
    updated_player_states: dict[str, dict[str, Any]] | None = None,
) -> ActionResolution:
    """Create a resolution containing no effects."""

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=outcome,
            message=reason,
        ),
        effects=(),
        updated_player_states=updated_player_states,
    )


_PRIVATE_NOTIFICATION_LIMIT = 10

CORRUPTOR_EXCEPTION_ROLES = {"king"}

BRAINWASH_EXCEPTION_ROLES = {"group_mafia", "cop", "king", "rogue", "granny", "joker"}


def _append_private_notification(
    statuses: dict[str, Any],
    notification_type: str,
    message: str,
    round_number: int,
) -> None:
    notifications = list(statuses.get("private_notifications") or [])
    notifications.append(
        {
            "type": notification_type,
            "message": message,
            "round_number": round_number,
        }
    )
    statuses["private_notifications"] = notifications[-_PRIVATE_NOTIFICATION_LIMIT:]


def _consume_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]] | ActionResolution:
    """Consume an active power and return its updated state."""
    if intent.power_id is None:
        return _failed_resolution(
            intent,
            "Night power resolution requires a power ID.",
        )

    actor_state = context.player_states.get(intent.actor_id)
    if actor_state is None:
        return _failed_resolution(intent, "Actor state is missing.")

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

    if not use_result.consumed and use_result.reason != "Repeatable power does not consume a finite use.":
        return _failed_resolution(
            intent,
            use_result.reason or "Power was not consumed.",
            outcome=ResolutionOutcome.NO_EFFECT,
        )

    updated_player_states = deepcopy(context.player_states)
    updated_player_states[intent.actor_id]["powers"] = updated_powers
    return updated_powers, updated_player_states


def _validate_joker_hunter_nightly_choice(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution | None:
    """Joker Hunter may choose either check or kill once per night."""
    if intent.power_id not in {"check_joker", "kill_joker"}:
        return None
    actor = context.player_states.get(intent.actor_id) or {}
    statuses = actor.get("statuses") if isinstance(actor.get("statuses"), dict) else {}
    round_number = int(context.validation_context.round_number)
    used_round = statuses.get("joker_hunter_action_round")
    if used_round == round_number:
        return _failed_resolution(
            intent,
            "Joker Hunter can use either the Joker check or the kill, not both in the same night.",
            outcome=ResolutionOutcome.NO_EFFECT,
        )
    return None


def _resolve_information_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """
    Resolve powers whose primary result is information for the actor.

    The information is returned in the action result rather than inserted
    into shared player state. This keeps investigation results private to
    the action submitter; later public-reveal powers can explicitly emit a
    separate reveal effect.
    """
    choice_error = _validate_joker_hunter_nightly_choice(intent, context)
    if choice_error is not None:
        return choice_error

    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated_player_states = consumed
    power_id = intent.power_id

    if power_id in {
        "inspect_true_role",
        "check_alignment",
        "check_joker",
        "reveal_role",
        "inspect_dead_role",
        "force_role_reveal",
    }:
        target_id = intent.target_ids[0]
        target = context.player_states[target_id]

        statuses = target.get("statuses") if isinstance(target.get("statuses"), dict) else {}
        is_framed = bool(statuses.get("framed"))
        if power_id == "inspect_true_role":
            # "True role" means the target's current actual role. This is
            # especially important for Imposter: Diva sees Imposter's true
            # role, not a fake reveal choice.
            value = target.get("current_role")
            label = "true role"
        elif power_id == "check_alignment":
            # Godfather appears Not Mafia to Cop/Jack checks. Framing cannot
            # turn an already-Mafia target into a Mafia result because the
            # rules explicitly say already-Mafia targets are unaffected.
            role_id = target.get("current_role")
            if role_id == "godfather":
                value = "NOT MAFIA"
            else:
                value = "MAFIA" if is_framed else target.get("current_alignment")
            label = "alignment"
            statuses = dict(statuses)
            statuses["checked_mafia"] = value == "MAFIA"
            target["statuses"] = statuses
        elif power_id == "check_joker":
            value = "JOKER" if target.get("current_role") == "joker" else "NOT JOKER"
            label = "joker status"
        elif power_id == "force_role_reveal":
            # Hypnotist does not reveal the role immediately. The v1.2 rule
            # creates a pending obligation that God enforces on the target's
            # next qualifying statement (within its first 20 words).
            actor = updated_player_states[intent.actor_id]
            target = updated_player_states[target_id]
            target_statuses = dict(target.get("statuses") or {})
            target_statuses["hypnotist_pending_reveal"] = {
                "hypnotist_id": intent.actor_id,
                "target_role": target.get("current_role"),
                "round_number": int(context.validation_context.round_number),
                "max_words": 20,
            }
            _append_private_notification(
                target_statuses,
                "HYPNOTIZED",
                "You are hypnotized. Your next qualifying statement must reveal your role within the first 20 words.",
                context.validation_context.round_number,
            )
            target["statuses"] = target_statuses
            effect = ResolutionEffect(
                effect_type="HYPNOTIST_REVEAL_PENDING",
                actor_id=intent.actor_id,
                target_ids=(target_id,),
                data={
                    "power_id": power_id,
                    "max_words": 20,
                    "private_to_actor": False,
                    "target_notified": False,
                },
            )
            return ActionResolution(
                result=_build_result(
                    intent=intent,
                    outcome=ResolutionOutcome.SUCCESS,
                    successful_targets=(target_id,),
                    message="Role reveal forced for the target's next qualifying statement.",
                ),
                effects=(effect,),
                updated_player_states=updated_player_states,
            )
        else:
            # Imposter's fake role is used by ordinary role-reveal effects,
            # while Diva's inspect_true_role deliberately bypasses it. The
            # fake role never changes the Imposter's actual role or powers.
            fake_role = statuses.get("imposter_fake_role")
            value = (
                fake_role
                if isinstance(fake_role, str) and fake_role
                else ("normal_mafia" if is_framed else target.get("current_role"))
            )
            label = "role"

        if value is None:
            return _failed_resolution(
                intent,
                "Target role information is unavailable.",
            )

        effect_type = (
            "ROLE_INFORMATION_REVEALED"
            if power_id != "force_role_reveal"
            else "FORCED_ROLE_REVEAL"
        )
        if power_id in {"check_joker"}:
            actor = updated_player_states[intent.actor_id]
            actor_statuses = dict(actor.get("statuses") or {})
            actor_statuses["joker_hunter_action_round"] = int(context.validation_context.round_number)
            actor["statuses"] = actor_statuses

        effect = ResolutionEffect(
            effect_type=effect_type,
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={
                "power_id": power_id,
                "information": label,
                "value": value,
                "private_to_actor": power_id != "force_role_reveal",
            },
        )
        return ActionResolution(
            result=_build_result(
                intent=intent,
                outcome=ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message=f"{label.title()}: {value}.",
            ),
            effects=(effect,),
            updated_player_states=updated_player_states,
        )

    if power_id == "dead_role_request":
        effect = ResolutionEffect(
            effect_type="DEAD_ROLE_REQUEST",
            actor_id=intent.actor_id,
            data={
                "power_id": power_id,
                "private_to_actor": False,
                "reveal_at_morning": True,
            },
        )
        return ActionResolution(
            result=_build_result(
                intent=intent,
                outcome=ResolutionOutcome.SUCCESS,
                message="Dead-role request resolved.",
            ),
            effects=(effect,),
            updated_player_states=updated_player_states,
        )

    return _failed_resolution(
        intent,
        f"Information power '{power_id}' is not implemented.",
    )


def _role_definition(
    context: ResolutionContext,
    role_id: str | None,
):
    """Return a configured role definition when available."""
    if context.role_config is None or role_id is None:
        return None
    return next(
        (role for role in context.role_config.roles if role.id == role_id),
        None,
    )


def _copy_role_state(
    *,
    actor_state: dict[str, Any],
    target_state: dict[str, Any],
    target_id: str,
) -> dict[str, Any]:
    """Copy the target's current role identity and runtime powers."""
    updated = deepcopy(actor_state)
    role = target_state.get("current_role")
    updated["current_role"] = role
    updated["current_alignment"] = target_state.get("current_alignment")
    updated["team"] = target_state.get("team")
    copied_powers = deepcopy(target_state.get("powers") or {})
    # Doppelgänger explicitly copies no daytime powers. Shapeshifter has no
    # such exclusion in the rules, so its copied power state remains intact.
    updated["powers"] = copied_powers
    updated["statuses"] = deepcopy(target_state.get("statuses") or {})

    merge_inherited_action_history(updated, target_state)

    history = list(updated.get("role_history") or [])
    history.append(
        {
            "role": role,
            "source": "POWER_COPY",
            "source_player_id": target_id,
        }
    )
    updated["role_history"] = history
    return updated


def _resolve_role_copy_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Resolve role-copy and resurrection powers."""
    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated_player_states = consumed
    power_id = intent.power_id
    target_id = intent.target_ids[0]
    target = context.player_states[target_id]
    actor = updated_player_states[intent.actor_id]

    if power_id == "copy_target_role" and actor.get("current_role") == "thorne":
        target_role = target.get("current_role")
        if not target_role:
            return _failed_resolution(intent, "Target role information is unavailable.")
        effect = ResolutionEffect(
            effect_type="THORNE_COPY_ON_SUCCESS",
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={
                "power_id": power_id,
                "target_role": target_role,
                "target_alignment": target.get("current_alignment"),
                "target_team": target.get("team"),
                "target_powers": deepcopy(target.get("powers") or {}),
                "target_statuses": deepcopy(target.get("statuses") or {}),
            },
        )
        # Thorne's copy is contingent on the nighttime kill succeeding.
        effect_kill = ResolutionEffect(
            effect_type="NIGHT_KILL_ATTEMPT",
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={"killer_power_id": "copy_target_role", "cause": "NIGHT_KILL", "thorne_copy": True},
        )
        return ActionResolution(
            result=_build_result(intent, ResolutionOutcome.SUCCESS, successful_targets=(target_id,), message="Thorne attack accepted."),
            effects=(effect_kill, effect),
            updated_player_states=updated_player_states,
        )

    if power_id == "resurrect":
        if context.validation_context.players[target_id].alive:
            return _failed_resolution(intent, "Target is already alive.")
        if target.get("current_alignment") == "MAFIA":
            return _failed_resolution(
                intent,
                "Witch cannot resurrect a Mafia-aligned player.",
            )

        actor_effect = ResolutionEffect(
            effect_type="RESURRECT",
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={
                "power_id": power_id,
                "newest_seat": True,
            },
        )
        updated_player_states[target_id]["alive"] = True
        updated_player_states[target_id]["death_info"] = None
        return ActionResolution(
            result=_build_result(
                intent=intent,
                outcome=ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="Resurrection accepted.",
            ),
            effects=(actor_effect,),
            updated_player_states=updated_player_states,
        )

    target_role = target.get("current_role")
    target_def = _role_definition(context, target_role)

    if power_id == "copy_dead_villager":
        if context.validation_context.players[target_id].alive:
            return _failed_resolution(intent, "Target must be dead.")
        if target.get("current_alignment") != "VILLAGER":
            return _failed_resolution(intent, "Target must be Villager-aligned.")
    elif power_id == "copy_dead_group_mafia":
        if context.validation_context.players[target_id].alive:
            return _failed_resolution(intent, "Target must be dead.")
        if target.get("team") != "GROUP_MAFIA":
            return _failed_resolution(intent, "Target must be Group Mafia.")
    elif power_id == "copy_target_role":
        if not target_role:
            return _failed_resolution(intent, "Target role information is unavailable.")

    if target_def is None:
        return _failed_resolution(intent, "Target role definition is unavailable.")

    updated_player_states[intent.actor_id] = _copy_role_state(
        actor_state=actor,
        target_state=target,
        target_id=target_id,
    )
    if power_id == "copy_dead_villager":
        copied = dict(updated_player_states[intent.actor_id].get("powers") or {})
        for daytime_power in ("king_elimination", "suicide_bomber", "replace_final_vote_slot", "reveal_role"):
            copied.pop(daytime_power, None)
        updated_player_states[intent.actor_id]["powers"] = copied

    copied_power_ids = list((updated_player_states[intent.actor_id].get("powers") or {}).keys())
    ownership_transfer = (
        actor.get("current_role") == "doppelganger"
        and power_id in {"copy_dead_villager", "copy_dead_group_mafia"}
    )
    if ownership_transfer:
        target_state = updated_player_states[target_id]
        target_state["powers"] = {
            key: value for key, value in dict(target_state.get("powers") or {}).items()
            if key not in set(copied_power_ids)
        }

    effect = ResolutionEffect(
        effect_type="ROLE_COPIED",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "power_id": power_id,
            "copied_role": target_role,
            "copied_alignment": target.get("current_alignment"),
            "copied_team": target.get("team"),
            "private_to_actor": False,
            "ownership_transfer": ownership_transfer,
            "stolen_power_ids": copied_power_ids if ownership_transfer else [],
        },
    )
    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=(target_id,),
            message=f"Copied role: {target_role}.",
        ),
        effects=(effect,),
        updated_player_states=updated_player_states,
    )


def _resolve_borrowed_night_power(
    intent: ActionIntent,
    context: ResolutionContext,
    *,
    steal: bool,
) -> ActionResolution:
    """Resolve Thief/Parasite use of another player's active night power.

    The selected power is executed by the Thief/Parasite immediately, using
    the original owner's power state as the source of truth. Consumable uses
    are therefore consumed from the original owner, while the resulting
    effects are attributed to the controller.
    """
    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    owner_id = intent.target_ids[0]
    selected_key = "stolen_power_id" if steal else "controlled_power_id"
    selected_power_id = intent.metadata.get(selected_key)
    target_key = "stolen_target_ids" if steal else "controlled_target_ids"
    selected_target_ids = intent.metadata.get(target_key, [])

    if not isinstance(selected_power_id, str) or not selected_power_id:
        return _failed_resolution(
            intent,
            f"{intent.power_id} requires a selected power.",
        )

    owner = context.player_states.get(owner_id)
    if owner is None:
        return _failed_resolution(intent, "Power owner state is missing.")

    owner_powers = owner.get("powers")
    if not isinstance(owner_powers, dict) or selected_power_id not in owner_powers:
        return _failed_resolution(
            intent,
            f"Power owner does not have power '{selected_power_id}'.",
        )

    selected_power = owner_powers[selected_power_id]
    if not isinstance(selected_power, dict) or selected_power.get("kind") != "ACTIVE":
        return _failed_resolution(
            intent,
            f"Power '{selected_power_id}' is passive and cannot be "
            f"{'stolen' if steal else 'controlled'}.",
        )

    if selected_power_id in {
        "steal_power",
        "control_power",
        "king_elimination",
        "suicide_bomber",
        "reveal_role",
        "replace_final_vote_slot",
    }:
        return _failed_resolution(
            intent,
            f"Power '{selected_power_id}' is not a stealable/controllable "
            "night power.",
        )

    if not isinstance(selected_target_ids, list) or not all(
        isinstance(value, str) and value for value in selected_target_ids
    ):
        return _failed_resolution(
            intent,
            "Borrowed power target IDs must be a list of player IDs.",
        )

    virtual_states = deepcopy(context.player_states)
    virtual_states[intent.actor_id]["powers"] = deepcopy(owner_powers)

    delegated_intent = ActionIntent(
        actor_id=intent.actor_id,
        action_kind=ActionKind.NIGHT_POWER,
        power_id=selected_power_id,
        target_ids=tuple(selected_target_ids),
        metadata={
            **dict(intent.metadata),
            "borrowed_from": owner_id,
        },
    )
    delegated_players = dict(context.validation_context.players)
    owner_validation = context.validation_context.players.get(owner_id)
    if owner_validation is None:
        return _failed_resolution(intent, "Power owner validation state is missing.")
    delegated_players[intent.actor_id] = type(owner_validation)(
        player_id=intent.actor_id,
        alive=owner_validation.alive,
        in_game=owner_validation.in_game,
        connection_state=owner_validation.connection_state,
        current_role=owner_validation.current_role,
        powers=deepcopy(owner_validation.powers),
    )
    delegated_validation = ValidationContext(
        phase=context.validation_context.phase,
        round_number=context.validation_context.round_number,
        round_zero_powers_enabled=context.validation_context.round_zero_powers_enabled,
        players=delegated_players,
    )
    delegated_validation_result = validate_action(
        intent=delegated_intent,
        context=delegated_validation,
        role_config=context.role_config,
    )
    if not delegated_validation_result.valid:
        return _failed_resolution(
            intent,
            delegated_validation_result.reason or "Borrowed power validation failed.",
            outcome=ResolutionOutcome.INVALID,
        )

    delegated_context = ResolutionContext(
        validation_context=delegated_validation,
        player_states=virtual_states,
        role_config=context.role_config,
    )
    delegated = _resolve_night_power(delegated_intent, delegated_context)
    if delegated.result.outcome != ResolutionOutcome.SUCCESS:
        return _failed_resolution(
            intent,
            delegated.result.message or "Borrowed power had no successful effect.",
            outcome=delegated.result.outcome,
        )

    # Preserve the controller's own consumed steal/control power and merge
    # the delegated effects/state back into the real action result.
    merged_states = deepcopy(updated)
    delegated_states = delegated.updated_player_states or {}
    for player_id, player_state in delegated_states.items():
        if player_id == intent.actor_id:
            merged = deepcopy(merged_states.get(player_id, {}))
            delegated_player = deepcopy(player_state)
            delegated_player["powers"] = merged.get("powers", delegated_player.get("powers", {}))
            merged.update({
                key: value
                for key, value in delegated_player.items()
                if key != "powers"
            })
            merged_states[player_id] = merged
        else:
            merged_states[player_id] = deepcopy(player_state)

    # The original owner's consumable power state is authoritative.
    if delegated_states.get(intent.actor_id, {}).get("powers") is not None:
        merged_states[owner_id]["powers"] = deepcopy(
            delegated_states.get(intent.actor_id, {}).get("powers", owner_powers)
        )

    if steal:
        owner_statuses = dict(merged_states[owner_id].get("statuses") or {})
        _append_private_notification(
            owner_statuses,
            "POWER_STOLEN",
            "Your power was stolen.",
            context.validation_context.round_number,
        )
        merged_states[owner_id]["statuses"] = owner_statuses

    controller_statuses = dict(merged_states[intent.actor_id].get("statuses") or {})
    effects = list(delegated.effects)
    effects.insert(
        0,
        ResolutionEffect(
            effect_type="POWER_STOLEN" if steal else "POWER_CONTROLLED",
            actor_id=intent.actor_id,
            target_ids=(owner_id,),
            data={
                "power_id": intent.power_id,
                "borrowed_power_id": selected_power_id,
                "power_owner_id": owner_id,
                "target_notified": steal,
                "private_to_actor": not steal,
            },
        ),
    )

    if not steal:
        controller_statuses["parasite_target_id"] = owner_id
        merged_states[intent.actor_id]["statuses"] = controller_statuses

    return ActionResolution(
        result=_build_result(
            intent,
            ResolutionOutcome.SUCCESS,
            successful_targets=(owner_id,),
            message=(
                f"Stole '{selected_power_id}' from the target."
                if steal
                else f"Controlled '{selected_power_id}' from the target."
            ),
        ),
        effects=tuple(effects),
        updated_player_states=merged_states,
    )


def _resolve_control_and_mafia_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Resolve communication, nullification, corruption, framing, and gun powers."""
    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    power_id = intent.power_id

    if power_id in {"protect", "save"}:
        target_id = intent.target_ids[0]
        return ActionResolution(
            result=_build_result(
                intent,
                ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="The target is protected from nighttime killing this night.",
            ),
            effects=(
                ResolutionEffect(
                    effect_type="PLAYER_PROTECTED",
                    actor_id=intent.actor_id,
                    target_ids=(target_id,),
                    data={"power_id": power_id},
                ),
            ),
            updated_player_states=updated,
        )

    if power_id == "role_block":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        _append_private_notification(
            statuses,
            "DRUNK",
            "You are drunk. Your nighttime action is blocked.",
            context.validation_context.round_number,
        )
        target["statuses"] = statuses
        return ActionResolution(
            result=_build_result(
                intent,
                ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="The target is drunk and their nighttime action is blocked.",
            ),
            effects=(
                ResolutionEffect(
                    effect_type="PLAYER_ROLE_BLOCKED",
                    actor_id=intent.actor_id,
                    target_ids=(target_id,),
                    data={
                        "power_id": power_id,
                        "target_notified": True,
                        "message": "You are drunk. Your nighttime action is blocked.",
                    },
                ),
            ),
            updated_player_states=updated,
        )

    def _shogun_retaliation(target_id: str) -> ResolutionEffect | None:
        target_state = updated.get(target_id)
        if not isinstance(target_state, dict) or target_state.get("current_role") != "shogun":
            return None
        return ResolutionEffect(effect_type="SHOGUN_RETALIATION", actor_id=intent.actor_id, target_ids=(intent.actor_id,), data={"power_id": power_id, "shogun_id": target_id, "reason": "Successful direct use of a retaliatory power on Shogun."})

    if power_id == "mute":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        statuses["muted_until_round"] = int(context.validation_context.round_number) + 1
        _append_private_notification(
            statuses,
            "MUTED",
            "You have been muted by Cat. You cannot speak during the affected day.",
            context.validation_context.round_number,
        )
        target["statuses"] = statuses
        return ActionResolution(
            result=_build_result(
                intent, ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message=f"{target.get('display_name', target_id)} is muted this round and can't speak anything.",
            ),
            effects=(ResolutionEffect(
                effect_type="PLAYER_MUTED",
                actor_id=intent.actor_id,
                target_ids=(target_id,),
                data={
                    "power_id": power_id,
                    "message": f"{target.get('display_name', target_id)} is muted this round and can't speak anything.",
                    "muted_until_round": int(context.validation_context.round_number) + 1,
                },
            ),),
            updated_player_states=updated,
        )

    if power_id == "silence_day":
        return ActionResolution(
            result=_build_result(
                intent, ResolutionOutcome.SUCCESS,
                message="Everyone in the village is muted for the next day. God can still communicate.",
            ),
            effects=(ResolutionEffect(
                effect_type="VILLAGE_SILENCED",
                actor_id=intent.actor_id,
                data={
                    "power_id": power_id,
                    "message": "Everyone in the village is muted for the next day. God can still communicate.",
                    "silenced_until_round": int(context.validation_context.round_number) + 1,
                },
            ),),
            updated_player_states=updated,
        )

    if power_id == "brainwash":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        target_role = target.get("current_role")
        target_definition = _role_definition(context, target_role)
        target_is_group_mafia = bool(
            target_definition is not None
            and getattr(target_definition, "team", None) == "GROUP_MAFIA"
        )

        # These roles are immune to Brainwash. The target restriction is also
        # enforced during submission validation; this resolver guard protects
        # the engine if a stored/legacy action reaches resolution anyway.
        if target_role in BRAINWASH_EXCEPTION_ROLES or target_is_group_mafia:
            return ActionResolution(
                result=_build_result(
                    intent,
                    ResolutionOutcome.NO_EFFECT,
                    successful_targets=(),
                    blocked_targets=(target_id,),
                    message="This action has no effect on that target.",
                ),
                effects=(),
                updated_player_states=updated,
            )

        target_powers = dict(target.get("powers") or {})
        if target_role == "speaker":
            if "dead_role_request" in target_powers:
                target_powers["dead_role_request"] = dict(target_powers["dead_role_request"])
                target_powers["dead_role_request"]["enabled"] = False
        else:
            target_powers = disable_all_powers(target_powers)
        target["powers"] = target_powers
        statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        statuses["brainwashed"] = True
        notifications = list(statuses.get("private_notifications") or [])
        notifications.append({
            "type": "BRAINWASHED",
            "message": "Your powers have been permanently disabled by Brainwash.",
            "round_number": context.validation_context.round_number,
        })
        statuses["private_notifications"] = notifications[-10:]
        target["statuses"] = statuses
        effects = [ResolutionEffect(
            effect_type="BRAINWASHED",
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={"power_id": power_id, "target_notified": True},
        )]
        retaliation = _shogun_retaliation(target_id)
        if retaliation is not None:
            effects.append(retaliation)
        return ActionResolution(
            result=_build_result(
                intent,
                ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="Brainwash submitted.",
            ),
            effects=tuple(effects),
            updated_player_states=updated,
        )

    if power_id == "corrupt":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        actor = updated[intent.actor_id]
        actor_statuses = dict(actor.get("statuses") or {}) if isinstance(actor.get("statuses"), dict) else {}
        target_statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        previous_target = actor_statuses.get("corrupt_target_id")
        if previous_target and previous_target != target_id:
            return _failed_resolution(intent, "Corruptor already has an active corruption link.")

        # Some roles are explicit Corruptor exceptions.  The Corruptor must
        # still consume its one-time power when it attempts such a target,
        # but must not be told that the attempt was ineffective or why.
        # King is the currently defined Corruptor exception.  Keep the
        # internal result successful/generic so the actor only learns that
        # their power was consumed.
        if target.get("current_role") in CORRUPTOR_EXCEPTION_ROLES:
            return ActionResolution(
                result=_build_result(
                    intent,
                    ResolutionOutcome.SUCCESS,
                    successful_targets=(),
                    blocked_targets=(),
                    message="Power consumed.",
                ),
                effects=(),
                updated_player_states=updated,
            )

        actor_statuses["corrupt_target_id"] = target_id
        target_statuses["corrupted"] = True
        target_statuses["corrupted_by"] = intent.actor_id
        actor["statuses"] = actor_statuses
        target["statuses"] = target_statuses
        effects = [ResolutionEffect(effect_type="CORRUPTED", actor_id=intent.actor_id, target_ids=(target_id,), data={"power_id": power_id, "corruptor_id": intent.actor_id})]
        retaliation = _shogun_retaliation(target_id)
        if retaliation is not None:
            effects.append(retaliation)
        return ActionResolution(result=_build_result(intent, ResolutionOutcome.SUCCESS, successful_targets=(target_id,), message="Target has been corrupted."), effects=tuple(effects), updated_player_states=updated)

    if power_id == "frame":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        statuses["framed"] = True
        statuses["framed_by"] = intent.actor_id
        _append_private_notification(
            statuses,
            "FRAMED",
            "Taken",
            context.validation_context.round_number,
        )
        target["statuses"] = statuses
        effects = [ResolutionEffect(effect_type="FRAMED", actor_id=intent.actor_id, target_ids=(target_id,), data={"power_id": power_id, "message": "Taken"})]
        retaliation = _shogun_retaliation(target_id)
        if retaliation is not None:
            effects.append(retaliation)
        return ActionResolution(result=_build_result(intent, ResolutionOutcome.SUCCESS, successful_targets=(target_id,), message="Target is framed for applicable investigations tonight."), effects=tuple(effects), updated_player_states=updated)

    if power_id == "save_once":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        target_statuses = dict(target.get("statuses") or {})
        if target_statuses.get("armorer_saved"):
            return _failed_resolution(intent, "Armorer cannot save the same player more than once across the game.", outcome=ResolutionOutcome.NO_EFFECT)
        target_statuses["armorer_saved"] = True
        target["statuses"] = target_statuses
        return ActionResolution(
            result=_build_result(intent, ResolutionOutcome.SUCCESS, successful_targets=(target_id,), message="The target is saved from nighttime killing for this night."),
            effects=(ResolutionEffect(effect_type="PLAYER_PROTECTED", actor_id=intent.actor_id, target_ids=(target_id,), data={"power_id": power_id, "armorer_saved": True}),),
            updated_player_states=updated,
        )

    if power_id == "give_gun":
        target_id = intent.target_ids[0]
        target = updated[target_id]
        powers = dict(target.get("powers") or {})
        powers["gun_kill"] = {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": "ONCE",
            "uses_remaining": 1,
            "granted_by": intent.actor_id,
            "granted_round": int(context.validation_context.round_number),
        }
        target["powers"] = powers
        statuses = dict(target.get("statuses") or {}) if isinstance(target.get("statuses"), dict) else {}
        _append_private_notification(
            statuses,
            "GUN_GRANTED",
            "You received a gun. You may use it once tonight.",
            context.validation_context.round_number,
        )
        target["statuses"] = statuses
        return ActionResolution(
            result=_build_result(
                intent, ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="A gun has been given to the target for use tonight.",
            ),
            effects=(ResolutionEffect(
                effect_type="GUN_GRANTED",
                actor_id=intent.actor_id,
                target_ids=(target_id,),
                data={"power_id": power_id, "granted_power_id": "gun_kill"},
            ),),
            updated_player_states=updated,
        )

    if power_id == "gun_kill":
        target_id = intent.target_ids[0]
        return ActionResolution(
            result=_build_result(
                intent, ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="Gun kill attempt accepted.",
            ),
            effects=(ResolutionEffect(
                effect_type="NIGHT_KILL_ATTEMPT",
                actor_id=intent.actor_id,
                target_ids=(target_id,),
                data={"killer_power_id": "gun_kill", "cause": "NIGHT_KILL", "gun_granted_by": (context.player_states[intent.actor_id].get("powers") or {}).get("gun_kill", {}).get("granted_by")},
            ),),
            updated_player_states=updated,
        )

    raise ActionResolutionError(f"Unsupported control/mafia power '{power_id}'.")


def _resolve_day_candidate_control_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Resolve Pollster and Lawyer effects that shape the next day."""
    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    power_id = intent.power_id
    actor = updated[intent.actor_id]
    statuses = dict(actor.get("statuses") or {})
    round_number = int(context.validation_context.round_number)

    if power_id == "protect_from_voteout":
        if statuses.get("lawyer_used_round") == round_number:
            return _failed_resolution(
                intent,
                "Lawyer can only protect one player per round.",
                outcome=ResolutionOutcome.NO_EFFECT,
            )
        target_id = intent.target_ids[0]
        statuses["lawyer_used_round"] = round_number
        actor["statuses"] = statuses
        effect = ResolutionEffect(
            effect_type="LAWYER_PROTECTION_SET",
            actor_id=intent.actor_id,
            target_ids=(target_id,),
            data={
                "power_id": power_id,
                "round_number": round_number,
                "private_to_actor": False,
            },
        )
        return ActionResolution(
            result=_build_result(
                intent,
                ResolutionOutcome.SUCCESS,
                successful_targets=(target_id,),
                message="The selected player is protected from normal daytime elimination this round.",
            ),
            effects=(effect,),
            updated_player_states=updated,
        )

    if power_id == "restrict_day_candidates":
        selected = tuple(intent.target_ids)
        effect = ResolutionEffect(
            effect_type="POLLSTER_RESTRICTION_SET",
            actor_id=intent.actor_id,
            target_ids=selected,
            data={
                "power_id": power_id,
                "round_number": round_number,
                "private_to_actor": False,
            },
        )
        return ActionResolution(
            result=_build_result(
                intent,
                ResolutionOutcome.SUCCESS,
                successful_targets=selected,
                message="The next day's normal vote candidates are restricted to the selected two players.",
            ),
            effects=(effect,),
            updated_player_states=updated,
        )

    raise ActionResolutionError(
        f"Unsupported day-candidate control power '{power_id}'."
    )


def _resolve_fake_role_reveal(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Choose an included setup role for the Imposter's nightly bluff."""
    actor = context.player_states.get(intent.actor_id)
    if actor is None or actor.get("current_role") != "imposter":
        return _failed_resolution(intent, "Only the Imposter can choose a fake role.")

    chosen_role = intent.metadata.get("fake_role_id")
    if not isinstance(chosen_role, str) or not chosen_role:
        return _failed_resolution(intent, "Imposter must choose a fake role from the setup.")

    # The rule says the apparent role must be one included in this game's
    # setup. Original roles remain available in player state even after
    # deaths or transformations, so they are the authoritative setup list.
    setup_roles = {
        player.get("original_role")
        for player in context.player_states.values()
        if isinstance(player, dict) and isinstance(player.get("original_role"), str)
    }
    if chosen_role not in setup_roles:
        return _failed_resolution(
            intent,
            f"Fake role '{chosen_role}' was not included in the game setup.",
        )

    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed
    _, updated_player_states = consumed

    imposter = updated_player_states[intent.actor_id]
    statuses = dict(imposter.get("statuses") or {})
    statuses["imposter_fake_role"] = chosen_role
    statuses["imposter_fake_role_round"] = int(context.validation_context.round_number)
    imposter["statuses"] = statuses

    effect = ResolutionEffect(
        effect_type="FAKE_ROLE_REVEAL",
        actor_id=intent.actor_id,
        data={
            "power_id": "fake_role_reveal",
            "fake_role_id": chosen_role,
            "private_to_actor": False,
        },
    )
    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            message=f"Imposter will appear as '{chosen_role}' when revealed tonight.",
        ),
        effects=(effect,),
        updated_player_states=updated_player_states,
    )


def _resolve_night_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Dispatch implemented power families; other powers use the legacy effect."""

    information_powers = {
        "inspect_true_role",
        "check_alignment",
        "check_joker",
        "reveal_role",
        "inspect_dead_role",
        "force_role_reveal",
        "dead_role_request",
    }
    if intent.power_id in information_powers:
        return _resolve_information_power(intent, context)

    if intent.power_id in {
        "copy_dead_villager",
        "copy_dead_group_mafia",
        "copy_target_role",
    }:
        return _resolve_role_copy_power(intent, context)

    if intent.power_id == "steal_power":
        return _resolve_borrowed_night_power(intent, context, steal=True)

    if intent.power_id == "control_power":
        return _resolve_borrowed_night_power(intent, context, steal=False)

    if intent.power_id in {
        "protect",
        "save",
        "role_block",
        "mute",
        "brainwash",
        "corrupt",
        "frame",
        "silence_day",
        "give_gun",
        "gun_kill",
        "save_once",
    }:
        return _resolve_control_and_mafia_power(intent, context)

    if intent.power_id == "fake_role_reveal":
        return _resolve_fake_role_reveal(intent, context)

    if intent.power_id in {
        "restrict_day_candidates",
        "protect_from_voteout",
    }:
        return _resolve_day_candidate_control_power(intent, context)

    if intent.power_id in {
        "jack_kill",
        "sergeant_kill",
        "crusader_kill",
        "kill_joker",
        "assassin_kill",
    }:
        return _resolve_direct_kill_power(intent, context)

    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated_player_states = consumed
    effect = ResolutionEffect(
        effect_type="POWER_EXECUTED",
        actor_id=intent.actor_id,
        target_ids=intent.target_ids,
        data={"power_id": intent.power_id},
    )
    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=intent.target_ids,
            message="Power execution accepted by the generic resolution framework.",
        ),
        effects=(effect,),
        updated_player_states=updated_player_states,
    )

def _resolve_direct_kill_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Resolve a power whose configured action is a direct night kill.

    The actual death is deliberately deferred to NightResolutionService so
    protections, redirects, immunities, and multi-kill interactions are
    resolved consistently with the Group Mafia kill.
    """
    choice_error = _validate_joker_hunter_nightly_choice(intent, context)
    if choice_error is not None:
        return choice_error

    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated_player_states = consumed
    if len(intent.target_ids) != 1:
        return _failed_resolution(
            intent,
            f"Power '{intent.power_id}' requires exactly one target.",
        )

    target_id = intent.target_ids[0]
    if target_id not in context.player_states:
        return _failed_resolution(intent, "Target state is missing.")

    if intent.power_id == "kill_joker":
        actor = updated_player_states[intent.actor_id]
        actor_statuses = dict(actor.get("statuses") or {})
        actor_statuses["joker_hunter_action_round"] = int(context.validation_context.round_number)
        actor["statuses"] = actor_statuses

    effect = ResolutionEffect(
        effect_type="NIGHT_KILL_ATTEMPT",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "killer_power_id": intent.power_id,
            "cause": "NIGHT_KILL",
        },
    )

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=(target_id,),
            message=f"Night kill attempt accepted for power '{intent.power_id}'.",
        ),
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


def _resolve_day_power(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Resolve active daytime powers that do not use the vote engine."""

    if intent.power_id == "resurrect":
        return _resolve_role_copy_power(intent, context)

    if intent.power_id != "reveal_role":
        raise ActionResolutionError(
            f"Unsupported daytime power '{intent.power_id}'."
        )

    actor = context.player_states[intent.actor_id]
    statuses = dict(actor.get("statuses") or {})
    round_number = int(context.validation_context.round_number)

    if statuses.get("lamb_used_day") == round_number:
        return _failed_resolution(
            intent,
            "Lamb has already used its daytime reveal this day.",
            outcome=ResolutionOutcome.NO_EFFECT,
        )

    consumed = _consume_power(intent, context)
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    updated[intent.actor_id]["statuses"] = {
        **dict(updated[intent.actor_id].get("statuses") or {}),
        "lamb_used_day": round_number,
    }

    target_id = intent.target_ids[0]
    target = updated[intent.target_ids[0]]

    # Lamb's role reveal is public, the target is unchanged, and the
    # Lamb sacrifices itself.  The application/death layer finalizes
    # the death; the resolver only declares the successful effects.
    reveal_effect = ResolutionEffect(
        effect_type="LAMB_ROLE_REVEAL",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "revealed_role": target.get("current_role"),
            "private_to_actor": False,
            "target_unchanged": True,
        },
    )
    sacrifice_effect = ResolutionEffect(
        effect_type="LAMB_SELF_SACRIFICE",
        actor_id=intent.actor_id,
        target_ids=(intent.actor_id,),
        data={"cause": "LAMB_SACRIFICE"},
    )

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=(target_id,),
            message="Lamb reveals the target's role and sacrifices itself.",
        ),
        effects=(reveal_effect, sacrifice_effect),
        updated_player_states=updated,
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
    """Accept a King's once-per-day daytime elimination request."""

    actor = context.player_states[intent.actor_id]
    statuses = dict(actor.get("statuses") or {})
    round_number = int(context.validation_context.round_number)

    if statuses.get("king_used_day") == round_number:
        return _failed_resolution(
            intent,
            "King has already used the daytime elimination this day.",
            outcome=ResolutionOutcome.NO_EFFECT,
        )

    consumed = _consume_power(
        ActionIntent(
            actor_id=intent.actor_id,
            action_kind=ActionKind.NIGHT_POWER,
            power_id="king_elimination",
            target_ids=intent.target_ids,
            metadata=intent.metadata,
        ),
        context,
    )
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    updated[intent.actor_id]["statuses"] = {
        **dict(updated[intent.actor_id].get("statuses") or {}),
        "king_used_day": round_number,
    }

    target_id = intent.target_ids[0]
    effect = ResolutionEffect(
        effect_type="KING_DAY_INTERRUPTION_REQUESTED",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "cause": "KING_ELIMINATION",
            "round_number": round_number,
            "public_reveal": True,
            "ignores_normal_protection": True,
            "ignores_lawyer": True,
            "ignores_survivor": True,
        },
    )

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=(target_id,),
            message="King elimination accepted; the daytime interruption is pending resolution.",
        ),
        effects=(effect,),
        updated_player_states=updated,
    )


def _resolve_suicide_bomber(
    intent: ActionIntent,
    context: ResolutionContext,
) -> ActionResolution:
    """Accept a Suicide Bomber daytime kill request."""

    consumed = _consume_power(
        ActionIntent(
            actor_id=intent.actor_id,
            action_kind=ActionKind.NIGHT_POWER,
            power_id="suicide_bomber",
            target_ids=intent.target_ids,
            metadata=intent.metadata,
        ),
        context,
    )
    if isinstance(consumed, ActionResolution):
        return consumed

    _, updated = consumed
    target_id = intent.target_ids[0]

    effect = ResolutionEffect(
        effect_type="SUICIDE_BOMBER_DAY_INTERRUPTION_REQUESTED",
        actor_id=intent.actor_id,
        target_ids=(target_id,),
        data={
            "cause": "SUICIDE_BOMBER",
            "public_countdown_start": 7,
            "public_countdown_end": 0,
            "ignores_normal_protection": True,
            "king_immune": True,
            "joker_immune": True,
            "granny_retaliation": False,
        },
    )

    return ActionResolution(
        result=_build_result(
            intent=intent,
            outcome=ResolutionOutcome.SUCCESS,
            successful_targets=(target_id,),
            message="Suicide Bomber activation accepted; the daytime interruption is pending resolution.",
        ),
        effects=(effect,),
        updated_player_states=updated,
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
    protection, investigations, killing, and transformations to remain
    independently testable.
    """

    def __init__(self) -> None:
        self._handlers: dict[ActionKind, ResolutionHandler] = {
            ActionKind.NIGHT_POWER: _resolve_night_power,
            ActionKind.DAY_POWER: _resolve_day_power,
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
            if validation.hidden_target_restriction:
                # Hidden target restrictions are deliberately accepted at
                # submission time so the actor is not told the target's role.
                # When the stored action reaches Night resolution, consume the
                # power attempt but silently produce no effect. This keeps the
                # one-time/limited-use rule authoritative without exposing why
                # the target was immune.
                if intent.action_kind == ActionKind.NIGHT_POWER:
                    consumed = _consume_power(intent, context)
                elif intent.action_kind == ActionKind.SUICIDE_BOMBER:
                    consumed = _consume_power(
                        ActionIntent(
                            actor_id=intent.actor_id,
                            action_kind=ActionKind.NIGHT_POWER,
                            power_id="suicide_bomber",
                            target_ids=intent.target_ids,
                            metadata=intent.metadata,
                        ),
                        context,
                    )
                else:
                    consumed = None

                if isinstance(consumed, ActionResolution):
                    return consumed

                updated_player_states = consumed[1] if consumed is not None else None
                return _failed_resolution(
                    intent,
                    "This action has no effect on that target.",
                    outcome=ResolutionOutcome.NO_EFFECT,
                    updated_player_states=updated_player_states,
                )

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