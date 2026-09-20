from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.engine.action_resolution import ActionResolution, ResolutionEffect
from app.engine.death_queue import DeathQueue, FinalizedDeath
from app.engine.death_resolution import (
    DeathResolutionPlayer,
    DeathResolutionResult,
    DeathResolver,
    create_night_kill_event,
)
from app.engine.enums import DeathCause
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
    validate_runtime_game_state,
)


class NightResolutionServiceError(Exception):
    """Raised when a night-resolution operation cannot be completed safely."""


@dataclass(frozen=True)
class NightResolutionResult:
    """Result of resolving one complete set of already-resolved night actions."""

    finalized_deaths: tuple[FinalizedDeath, ...]
    effects: tuple[Any, ...]
    processed_action_count: int


class NightResolutionService:
    """
    Application boundary for resolving the effects of a completed night.

    ActionResolver remains responsible for resolving individual submitted
    actions into declarative effects. This service translates the supported
    killing effects into DeathEvents, runs the existing DeathQueue/DeathResolver
    pipeline, and applies the resulting player state back to RuntimeGameState.

    It intentionally does not implement role-specific night interactions that
    are not yet represented by ActionResolution effects.
    """

    SUPPORTED_KILL_EFFECTS = {
        "GROUP_MAFIA_KILL_ATTEMPT",
        "NIGHT_KILL_ATTEMPT",
    }

    def __init__(
        self,
        state: RuntimeGameState,
        death_resolver: DeathResolver | None = None,
    ) -> None:
        validate_runtime_game_state(state)
        self.state = state
        self.death_resolver = death_resolver or DeathResolver()

    @staticmethod
    def _to_resolution_player(
        player: RuntimePlayerState,
    ) -> DeathResolutionPlayer:
        statuses: dict[str, Any]
        if isinstance(player.statuses, dict):
            statuses = dict(player.statuses)
        else:
            statuses = {}

        powers = dict(player.powers) if isinstance(player.powers, dict) else {}
        role_history = (
            list(player.role_history)
            if isinstance(player.role_history, list)
            else []
        )

        return DeathResolutionPlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            seat=player.seat,
            current_role=player.current_role,
            original_role=player.original_role,
            current_alignment=player.current_alignment,
            team=player.team,
            statuses=statuses,
            powers=powers,
            role_history=role_history,
            death_info=(
                dict(player.death_info)
                if isinstance(player.death_info, dict)
                else None
            ),
        )

    def _build_death_players(self) -> dict[str, DeathResolutionPlayer]:
        return {
            player_id: self._to_resolution_player(player)
            for player_id, player in self.state.players.items()
        }

    @staticmethod
    def _effect_data(effect: ResolutionEffect) -> dict[str, Any]:
        return dict(effect.data) if isinstance(effect.data, dict) else {}

    def _enqueue_effect(
        self,
        queue: DeathQueue,
        effect: ResolutionEffect,
    ) -> bool:
        if effect.effect_type not in self.SUPPORTED_KILL_EFFECTS:
            return False

        if len(effect.target_ids) != 1:
            raise NightResolutionServiceError(
                f"Night kill effect '{effect.effect_type}' must contain exactly one target."
            )

        target_id = effect.target_ids[0]
        if target_id not in self.state.players:
            raise NightResolutionServiceError(
                f"Night kill effect references unknown target '{target_id}'."
            )

        if effect.actor_id not in self.state.players:
            raise NightResolutionServiceError(
                f"Night kill effect references unknown actor '{effect.actor_id}'."
            )

        data = self._effect_data(effect)
        killer_power_id = data.get("killer_power_id")

        if effect.effect_type == "GROUP_MAFIA_KILL_ATTEMPT":
            killer_power_id = killer_power_id or "group_mafia_kill"

        metadata: dict[str, Any] = {
            "effect_type": effect.effect_type,
        }

        if killer_power_id is not None:
            metadata["killer_power_id"] = killer_power_id

        queue.enqueue(
            create_night_kill_event(
                victim_id=target_id,
                source_id=effect.actor_id,
                metadata=metadata,
            )
        )
        return True

    def _build_death_queue(
        self,
        action_resolutions: tuple[ActionResolution, ...],
    ) -> tuple[DeathQueue, int]:
        queue = DeathQueue()
        processed = 0

        for resolution in action_resolutions:
            if not isinstance(resolution, ActionResolution):
                raise NightResolutionServiceError(
                    "Night resolutions must contain ActionResolution objects."
                )

            for effect in resolution.effects:
                if self._enqueue_effect(queue, effect):
                    processed += 1

        return queue, processed

    @staticmethod
    def _death_info(death: FinalizedDeath) -> dict[str, Any]:
        return {
            "cause": death.cause.value,
            "primary_source_id": death.primary_source_id,
            "contributing_source_ids": list(death.contributing_source_ids),
            "successful_kill": death.successful_kill,
            "prevented": death.prevented,
            "metadata": dict(death.metadata),
        }

    def _apply_result(
        self,
        result: DeathResolutionResult,
    ) -> None:
        for player_id, resolved_player in result.updated_players.items():
            runtime_player = self.state.players.get(player_id)
            if runtime_player is None:
                raise NightResolutionServiceError(
                    f"Death resolution returned unknown player '{player_id}'."
                )

            runtime_player.alive = resolved_player.alive
            runtime_player.in_game = resolved_player.in_game
            runtime_player.current_role = resolved_player.current_role
            runtime_player.original_role = resolved_player.original_role
            runtime_player.current_alignment = resolved_player.current_alignment
            runtime_player.team = resolved_player.team
            runtime_player.statuses = dict(resolved_player.statuses)
            runtime_player.powers = dict(resolved_player.powers)
            runtime_player.role_history = list(resolved_player.role_history)
            runtime_player.death_info = (
                dict(resolved_player.death_info)
                if resolved_player.death_info is not None
                else None
            )

        for death in result.finalized_deaths:
            runtime_player = self.state.players[death.victim_id]
            runtime_player.alive = False
            runtime_player.death_info = self._death_info(death)

    def resolve(
        self,
        action_resolutions: tuple[ActionResolution, ...] = (),
        *,
        converter_choices: dict[str, str] | None = None,
    ) -> NightResolutionResult:
        """
        Resolve all currently supplied night action results.

        Effects unsupported by the current night pipeline are deliberately
        ignored here; they remain available for later dedicated resolvers.
        """

        validate_runtime_game_state(self.state)

        queue, processed_count = self._build_death_queue(
            action_resolutions=action_resolutions,
        )

        players = self._build_death_players()

        death_result = self.death_resolver.resolve(
            queue=queue,
            players=players,
            converter_choices=converter_choices,
        )

        self._apply_result(death_result)

        return NightResolutionResult(
            finalized_deaths=death_result.finalized_deaths,
            effects=death_result.effects,
            processed_action_count=processed_count,
        )
