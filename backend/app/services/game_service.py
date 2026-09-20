from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.config.role_models import RoleConfiguration
from app.engine.action_resolution import (
    ActionResolution,
    ActionResolver,
    ResolutionContext,
)
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import Phase, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, validate_runtime_game_state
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
        )

    return ValidationContext(
        phase=_phase_to_engine_phase(state.phase_state.phase),
        round_number=state.phase_state.round_number,
        round_zero_powers_enabled=state.phase_state.round_number != 0,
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

    This service intentionally does not yet implement:
    - death-chain resolution
    - voting resolution
    - Mafia vote resolution
    - Bus Driver redirection
    - Brainwashing
    - Alcohol blocking
    - Thief stealing
    - Parasite control
    - protection resolution
    - transformations
    """

    def __init__(
        self,
        session: Session,
        role_config: RoleConfiguration | None = None,
        resolver: ActionResolver | None = None,
    ) -> None:
        self.session = session
        self.role_config = role_config
        self.resolver = resolver or ActionResolver()
        self.persistence = GamePersistence(session)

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

        self.persistence.synchronize_state(state)

        self.session.flush()

        return GameActionResponse(
            action_id=action.id,
            result=result,
            effects=resolution.effects,
        )