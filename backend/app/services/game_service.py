from copy import deepcopy
from time import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.config.power_models import PowerConfiguration, PowerUsage
from app.config.role_models import RoleConfiguration
from app.engine.action_resolution import (
    ActionResolution,
    ActionResolver,
    ResolutionContext,
)
from app.engine.action_validation import ValidationContext, ValidationPlayer, validate_action
from app.engine.enums import ActionKind, DeathCause, Phase, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, validate_runtime_game_state
from app.engine.player_history import append_action_history, build_action_history_entry
from app.engine.day_interruption import DayInterruptionKind, DayInterruptionRequest
from app.services.day_interruption_application_service import DayInterruptionApplicationService
from app.engine.phase_transition import GamePhase
from app.engine.types import ActionIntent, ResolutionResult
from app.services.game_persistence import GamePersistence


class GameServiceError(Exception):
    """Raised when an application-level game operation fails."""


@dataclass(frozen=True)
class GameActionResponse:
    """
    Application-level response for one submitted action.

    This keeps the API/application layer independent from SQLAlchemy
    model objects.
    """

    action_id: str | None
    result: ResolutionResult
    effects: tuple[Any, ...] = ()


def _phase_to_engine_phase(game_phase: GamePhase) -> Phase:
    """
    Convert the runtime game lifecycle phase into the action-engine phase.

    Action validation only accepts DAY, NIGHT, and MORNING as actionable
    game phases.
    """

    mapping = {
        GamePhase.DAY: Phase.DAY,
        GamePhase.NIGHT: Phase.NIGHT,
        GamePhase.MORNING: Phase.MORNING,
    }

    try:
        return mapping[game_phase]
    except KeyError as exc:
        raise GameServiceError(
            f"Actions cannot be processed during phase "
            f"'{game_phase.value}'."
        ) from exc


def _build_validation_context(
    state: RuntimeGameState,
) -> ValidationContext:
    """Build the validator's immutable view of runtime player state."""

    players: dict[str, ValidationPlayer] = {}

    for player in state.players.values():
        players[player.player_id] = ValidationPlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            current_role=player.current_role,
            powers=deepcopy(player.powers or {}),
            connection_state=player.connection_state,
            action_history=deepcopy(player.action_history or []),
        )

    return ValidationContext(
        phase=_phase_to_engine_phase(state.phase_state.phase),
        round_number=state.phase_state.round_number,
        round_zero_powers_enabled=(
            state.phase_state.phase != GamePhase.DAY
            or state.phase_state.round_number != 0
        ),
        players=players,
    )


def _build_resolution_player_states(
    state: RuntimeGameState,
) -> dict[str, dict[str, Any]]:
    """
    Build the mutable player-state representation expected by the resolver.
    """

    return {
        player.player_id: {
            "player_id": player.player_id,
            "display_name": player.display_name,
            "seat": player.seat,
            "alive": player.alive,
            "in_game": player.in_game,
            "original_role": player.original_role,
            "current_role": player.current_role,
            "original_alignment": player.original_alignment,
            "current_alignment": player.current_alignment,
            "team": player.team,
            "statuses": deepcopy(player.statuses),
            "powers": deepcopy(player.powers or {}),
            "role_history": deepcopy(player.role_history),
            "action_history": deepcopy(player.action_history),
            "death_info": deepcopy(player.death_info),
            "connection_state": player.connection_state,
            "metadata": deepcopy(player.metadata),
        }
        for player in state.players.values()
    }


def _resolution_result_to_dict(
    result: ResolutionResult,
) -> dict[str, Any]:
    """Convert a resolution result into JSON-safe persistence data."""

    return {
        "outcome": result.outcome.value,
        "actor_id": result.actor_id,
        "action_kind": result.action_kind.value,
        "power_id": result.power_id,
        "target_ids": list(result.target_ids),
        "successful_targets": list(result.successful_targets),
        "blocked_targets": list(result.blocked_targets),
        "message": result.message,
    }


def _effects_to_dict(
    effects: tuple[Any, ...],
) -> list[dict[str, Any]]:
    """Convert declarative action effects into JSON-safe data."""

    return [
        {
            "effect_type": effect.effect_type,
            "actor_id": getattr(effect, "actor_id", None),
            "target_ids": list(getattr(effect, "target_ids", ())),
            "data": deepcopy(getattr(effect, "data", {})),
        }
        for effect in effects
    ]


def _resolution_status(
    outcome: ResolutionOutcome,
) -> str:
    """Map an engine outcome to the persisted action status value."""

    if outcome == ResolutionOutcome.SUCCESS:
        return "RESOLVED"

    if outcome == ResolutionOutcome.NO_EFFECT:
        return "NO_EFFECT"

    if outcome in {
        ResolutionOutcome.BLOCKED,
        ResolutionOutcome.INVALID,
    }:
        return "INVALID"

    raise GameServiceError(
        f"Unsupported resolution outcome '{outcome.value}'."
    )


def _apply_updated_player_states(
    state: RuntimeGameState,
    updated_player_states: dict[str, dict[str, Any]] | None,
) -> None:
    """
    Apply resolver-produced state changes to runtime state.

    The resolver currently produces power-state updates. The application
    layer deliberately copies only fields that are explicitly returned,
    allowing future resolver systems to expand this safely.
    """

    if updated_player_states is None:
        return

    for player_id, updated in updated_player_states.items():
        player = state.players.get(player_id)

        if player is None:
            raise GameServiceError(
                f"Resolver returned state for unknown player "
                f"'{player_id}'."
            )

        if "alive" in updated:
            player.alive = updated["alive"]

        if "in_game" in updated:
            player.in_game = updated["in_game"]

        if "original_role" in updated:
            player.original_role = updated["original_role"]

        if "current_role" in updated:
            player.current_role = updated["current_role"]

        if "original_alignment" in updated:
            player.original_alignment = updated["original_alignment"]

        if "current_alignment" in updated:
            player.current_alignment = updated["current_alignment"]

        if "team" in updated:
            player.team = updated["team"]

        if "statuses" in updated:
            player.statuses = deepcopy(updated["statuses"])

        if "powers" in updated:
            player.powers = deepcopy(updated["powers"])

        if "role_history" in updated:
            player.role_history = deepcopy(updated["role_history"])

        if "action_history" in updated:
            player.action_history = deepcopy(updated["action_history"])

        if "death_info" in updated:
            player.death_info = deepcopy(updated["death_info"])

        if "connection_state" in updated:
            player.connection_state = updated["connection_state"]

        if "metadata" in updated:
            player.metadata = deepcopy(updated["metadata"])


class GameService:
    """
    Application service connecting runtime game state, the action engine,
    and persistence.

    Responsibilities at this stage:

    1. Validate the runtime state.
    2. Build the action-engine validation context.
    3. Resolve one ActionIntent.
    4. Persist the action and its result.
    5. Apply resolver-produced runtime state changes.
    6. Synchronize changed runtime state with persistence.

    This service intentionally does not implement the shared night death
    queue, voting resolution, Mafia vote resolution, or transformation
    resolution. Those systems run through their dedicated services.
    """

    def __init__(
        self,
        session: Session,
        role_config: RoleConfiguration | None = None,
        power_config: PowerConfiguration | None = None,
        resolver: ActionResolver | None = None,
    ) -> None:
        self.session = session
        self.role_config = role_config
        self.power_config = power_config
        self.resolver = resolver or ActionResolver()
        self.persistence = GamePersistence(session)

    @staticmethod
    def _initial_power_state(usage: PowerUsage, max_uses: int | None) -> dict[str, Any]:
        if usage == PowerUsage.REPEATABLE or usage == PowerUsage.PASSIVE:
            remaining: int | None = None
        elif usage == PowerUsage.ONCE:
            remaining = 1
        elif usage == PowerUsage.LIMITED:
            if max_uses is None:
                raise GameServiceError("LIMITED powers must define max_uses.")
            remaining = max_uses
        else:
            raise GameServiceError(f"Unsupported power usage '{usage}'.")
        return {
            "enabled": True,
            "kind": "ACTIVE" if usage != PowerUsage.PASSIVE else "PASSIVE",
            "usage": usage.value,
            "uses_remaining": remaining,
        }

    def _repair_missing_role_powers(
        self,
        state: RuntimeGameState,
        role_config: RoleConfiguration | None,
        power_config: PowerConfiguration | None,
    ) -> bool:
        """Restore configured role powers that are unexpectedly absent.

        Dynamic powers and explicitly disabled powers are preserved. This is
        a defensive repair for persisted/runtime drift; it never re-enables a
        power that already exists in the player's state.
        """
        if role_config is None or power_config is None:
            return False
        role_map = {role.id: role for role in role_config.roles}
        changed = False
        for player in state.players.values():
            role = role_map.get(player.current_role or "")
            if role is None:
                continue
            powers = dict(player.powers or {})
            player_changed = False
            for power_id in (*role.active_powers, *role.passive_powers):
                if power_id in powers:
                    continue
                definition = power_config.powers.get(power_id)
                if definition is None:
                    continue
                powers[power_id] = self._initial_power_state(
                    definition.usage, definition.max_uses
                )
                player_changed = True
            if player_changed:
                player.powers = powers
                changed = True
        return changed

    def _resolve(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        role_config: RoleConfiguration | None = None,
    ) -> ActionResolution:
        """Build resolver context and resolve one action."""

        validate_runtime_game_state(state)

        validation_context = _build_validation_context(state)
        player_states = _build_resolution_player_states(state)

        context = ResolutionContext(
            validation_context=validation_context,
            player_states=player_states,
            role_config=(
                role_config
                if role_config is not None
                else self.role_config
            ),
        )

        return self.resolver.resolve(
            intent=intent,
            context=context,
        )

    def resolve_action(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        role_config: RoleConfiguration | None = None,
    ) -> ActionResolution:
        """Resolve an action against the supplied runtime state.

        Night resolution uses this explicit method only after God requests
        resolution. Submission itself must not consume powers or apply role
        effects.
        """
        return self._resolve(state=state, intent=intent, role_config=role_config)

    @staticmethod
    def apply_resolution_state(
        state: RuntimeGameState,
        updated_player_states: dict[str, dict[str, Any]] | None,
    ) -> None:
        """Apply resolver state changes through the shared application helper."""
        _apply_updated_player_states(state, updated_player_states)

    def submit_action(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        role_config: RoleConfiguration | None = None,
    ) -> GameActionResponse:
        """
        Submit and resolve one player action.

        Invalid actions are persisted as blocked/invalid actions.
        Valid actions are persisted as submitted first, then updated with
        their resolution result.

        No database commit is performed here. The caller owns the
        transaction boundary.
        """

        effective_role_config = role_config if role_config is not None else self.role_config
        self._repair_missing_role_powers(
            state=state,
            role_config=effective_role_config,
            power_config=self.power_config,
        )
        validate_runtime_game_state(state)

        if state.phase_state.phase not in {
            GamePhase.DAY,
            GamePhase.NIGHT,
            GamePhase.MORNING,
        }:
            raise GameServiceError(
                f"Actions cannot be submitted during phase "
                f"'{state.phase_state.phase.value}'."
            )

        # Night actions are collected first and resolved only when God clicks
        # Resolve Night. Validation is safe to perform at submission time; it
        # does not consume uses or apply any role effect.
        if intent.action_kind in {ActionKind.NIGHT_POWER, ActionKind.GROUP_MAFIA_KILL}:
            validation = validate_action(
                intent=intent,
                context=_build_validation_context(state),
                role_config=effective_role_config,
            )
            if not validation.valid:
                if validation.hidden_target_restriction:
                    action = self.persistence.record_action_submitted(
                        state=state,
                        intent=intent,
                    )
                    submitted_result = ResolutionResult(
                        outcome=ResolutionOutcome.SUCCESS,
                        actor_id=intent.actor_id,
                        action_kind=intent.action_kind,
                        power_id=intent.power_id,
                        target_ids=intent.target_ids,
                        message="Action submitted. It will resolve when God resolves Night."
                        if intent.action_kind in {ActionKind.NIGHT_POWER, ActionKind.GROUP_MAFIA_KILL}
                        else "Action submitted.",
                    )
                    action.result = {
                        **_resolution_result_to_dict(submitted_result),
                        "round_number": state.phase_state.round_number,
                        "metadata": deepcopy(intent.metadata),
                        "effects": [],
                    }
                    self.session.flush()
                    return GameActionResponse(
                        action_id=action.id,
                        result=submitted_result,
                        effects=(),
                    )
                action = self.persistence.record_action_blocked(
                    state=state,
                    intent=intent,
                    reason=validation.reason or "Action validation failed.",
                )
                self.session.flush()
                return GameActionResponse(
                    action_id=action.id,
                    result=ResolutionResult(
                        outcome=ResolutionOutcome.INVALID,
                        actor_id=intent.actor_id,
                        action_kind=intent.action_kind,
                        power_id=intent.power_id,
                        target_ids=intent.target_ids,
                        message=validation.reason or "Action validation failed.",
                    ),
                )

            action = self.persistence.record_action_submitted(
                state=state,
                intent=intent,
            )
            submitted_result = ResolutionResult(
                outcome=ResolutionOutcome.SUCCESS,
                actor_id=intent.actor_id,
                action_kind=intent.action_kind,
                power_id=intent.power_id,
                target_ids=intent.target_ids,
                message="Action submitted. It will resolve when God resolves Night.",
            )
            action.result = {
                **_resolution_result_to_dict(submitted_result),
                "round_number": state.phase_state.round_number,
                "metadata": deepcopy(intent.metadata),
                "effects": [],
            }
            self.session.flush()
            return GameActionResponse(
                action_id=action.id,
                result=submitted_result,
                effects=(),
            )

        resolution = self._resolve(
            state=state,
            intent=intent,
            role_config=role_config,
        )

        result = resolution.result
        result_data = _resolution_result_to_dict(result)
        result_data["effects"] = _effects_to_dict(resolution.effects)

        if result.outcome == ResolutionOutcome.INVALID:
            action = self.persistence.record_action_blocked(
                state=state,
                intent=intent,
                reason=(
                    result.message
                    or "Action validation failed."
                ),
            )

            self.session.flush()

            return GameActionResponse(
                action_id=action.id,
                result=result,
                effects=resolution.effects,
            )

        action = self.persistence.record_action_submitted(
            state=state,
            intent=intent,
        )

        self.session.flush()

        _apply_updated_player_states(
            state=state,
            updated_player_states=resolution.updated_player_states,
        )

        self.persistence.update_action_result(
            action=action,
            status=_resolution_status(result.outcome),
            result=result_data,
        )

        for effect in resolution.effects:
            effect_type = getattr(effect, "effect_type", None)

            if effect_type == "RESURRECT":
                if len(effect.target_ids) != 1:
                    raise GameServiceError("RESURRECT must contain exactly one target.")
                target = state.players.get(effect.target_ids[0])
                if target is None:
                    raise GameServiceError(
                        f"Resurrection references unknown player '{effect.target_ids[0]}'."
                    )
                if not target.in_game:
                    raise GameServiceError("A player who has left the game cannot be resurrected.")
                target.alive = True
                target.death_info = None
                ownership = dict(state.metadata.get("role_power_ownership") or {})
                ownership_record = ownership.get(target.player_id)
                if isinstance(ownership_record, dict):
                    stolen = {value for value in ownership_record.get("power_ids", []) if isinstance(value, str)}
                    if stolen:
                        target.powers = {
                            key: value for key, value in dict(target.powers or {}).items()
                            if key not in stolen
                        }
                if (getattr(effect, "data", {}) or {}).get("newest_seat"):
                    target.seat = max(
                        (player.seat for player in state.players.values() if player.player_id != target.player_id),
                        default=0,
                    ) + 1
                self.persistence.record_player_resurrected(
                    state=state,
                    player_id=target.player_id,
                    actor_id=effect.actor_id,
                )

            if effect_type == "LAWYER_PROTECTION_SET":
                if len(effect.target_ids) != 1:
                    raise GameServiceError(
                        "LAWYER_PROTECTION_SET must contain exactly one target."
                    )
                state.day_vote_state.lawyer_protected_id = effect.target_ids[0]

            elif effect_type == "POLLSTER_RESTRICTION_SET":
                if len(effect.target_ids) != 2:
                    raise GameServiceError(
                        "POLLSTER_RESTRICTION_SET must contain exactly two targets."
                    )
                state.day_vote_state.pollster_selected_ids = tuple(effect.target_ids)

            elif effect_type == "LAMB_SELF_SACRIFICE":
                actor = state.players.get(effect.actor_id)
                if actor is None:
                    raise GameServiceError(
                        f"Lamb actor '{effect.actor_id}' does not exist."
                    )
                if not actor.alive or not actor.in_game:
                    raise GameServiceError(
                        "Lamb can only sacrifice while alive and in the game."
                    )
                actor.alive = False
                actor.death_info = {
                    "cause": DeathCause.SACRIFICE.value,
                    "primary_source_id": actor.player_id,
                    "successful_kill": False,
                    "prevented": False,
                    "metadata": {"role": "lamb"},
                }
                self.persistence.record_player_killed(
                    state=state,
                    player_id=actor.player_id,
                    death_info=actor.death_info,
                    actor_id=actor.player_id,
                )

            if effect_type in {
                "PLAYER_MUTED",
                "PLAYER_ROLE_BLOCKED",
                "PLAYER_PROTECTED",
                "VILLAGE_SILENCED",
                "BRAINWASHED",
                "CORRUPTED",
                "FRAMED",
                "GUN_GRANTED",
                "POWER_STOLEN",
                "POWER_CONTROLLED",
                "LAWYER_PROTECTION_SET",
                "POLLSTER_RESTRICTION_SET",
                "LAMB_ROLE_REVEAL",
                "KING_DAY_INTERRUPTION_REQUESTED",
                "SUICIDE_BOMBER_DAY_INTERRUPTION_REQUESTED",
            }:
                data = deepcopy(getattr(effect, "data", {}) or {})
                data["action_id"] = action.id
                self.persistence.append_event(
                    state=state,
                    event_type=effect_type,
                    actor_id=getattr(effect, "actor_id", None),
                    target_id=(
                        effect.target_ids[0]
                        if getattr(effect, "target_ids", ())
                        else None
                    ),
                    data=data,
                )

        interruption_effects = {
            "KING_DAY_INTERRUPTION_REQUESTED": DayInterruptionKind.KING,
            "SUICIDE_BOMBER_DAY_INTERRUPTION_REQUESTED": DayInterruptionKind.SUICIDE_BOMBER,
        }

        for effect in resolution.effects:
            effect_type = getattr(effect, "effect_type", None)
            interruption_kind = interruption_effects.get(effect_type)
            if interruption_kind is None:
                continue

            target_ids = tuple(getattr(effect, "target_ids", ()))
            if len(target_ids) != 1:
                raise GameServiceError(
                    f"{effect_type} must contain exactly one target."
                )

            interruption_service = DayInterruptionApplicationService(
                session=self.session,
                state=state,
            )
            interruption_service.register_request(
                request=DayInterruptionRequest(
                    request_id=action.id,
                    actor_id=effect.actor_id,
                    kind=interruption_kind,
                    target_id=target_ids[0],
                    accepted_at=time(),
                ),
            )
            interruption_service.resolve_pending()

        actor = state.players.get(intent.actor_id)
        if actor is not None:
            history_entry = build_action_history_entry(
                actor_id=actor.player_id,
                actor_display_name=actor.display_name,
                round_number=state.phase_state.round_number,
                phase=state.phase_state.phase.value,
                result=result,
                effects=resolution.effects,
                metadata=intent.metadata,
            )
            append_action_history(actor, history_entry)

        self.persistence.synchronize_state(state)

        self.session.flush()

        return GameActionResponse(
            action_id=action.id,
            result=result,
            effects=resolution.effects,
        )