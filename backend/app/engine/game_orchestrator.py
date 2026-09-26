from dataclasses import dataclass
from typing import Any

from app.config.power_models import PowerConfiguration
from app.config.role_models import RoleConfiguration
from app.engine.game_state import (
    GameStateError,
    RuntimeGameState,
    set_phase_state,
    set_starting_core_players,
)
from app.engine.phase_transition import (
    GamePhase,
    PhaseState,
    PhaseTransitionError,
    transition_phase,
)
from app.engine.power_state import disable_all_powers, enable_all_powers
from app.engine.role_assignment import RoleAssignmentResult
from app.engine.runtime_role_setup import (
    RuntimeRoleSetupError,
    apply_role_assignment,
)
from app.engine.victory_resolution import (
    VictoryEvaluation,
    VictoryOutcome,
    VictoryPlayer,
    VictoryResolutionError,
    VictoryResolver,
)


class GameOrchestratorError(Exception):
    """Raised when a game lifecycle operation cannot be completed."""


@dataclass(frozen=True)
class OrchestratorTransition:
    """Public result of one orchestrator phase transition."""

    previous_phase: GamePhase
    new_phase: GamePhase
    previous_round_number: int
    new_round_number: int


@dataclass(frozen=True)
class VictoryCheckResult:
    """
    Result of resolving one VICTORY_CHECK phase.

    The evaluation records the actual victory state.

    If the game continues, transition contains the transition into
    the next Day.

    If the game has ended, transition contains the transition into
    GAME_OVER.
    """

    evaluation: VictoryEvaluation
    transition: OrchestratorTransition


def _build_phase_state(
    result: Any,
) -> PhaseState:
    """Build the new runtime phase state from a validated transition."""

    return PhaseState(
        phase=result.new_phase,
        round_number=result.new_round_number,
        paused_from=result.paused_from,
    )


def _disable_round_zero_powers(
    state: RuntimeGameState,
) -> None:
    """
    Disable every currently assigned power for Round 0.

    Round 0 is the initial discussion/vote day and all powers are
    disabled during this phase. Usage counts are preserved so that
    powers are still available when normal Night/Day power use begins.
    """

    for player in state.players.values():
        if not player.in_game:
            continue

        if player.powers is None:
            player.powers = {}
            continue

        player.powers = disable_all_powers(player.powers)


def _effective_mafia_value(player: Any) -> int:
    """
    Determine one player's effective Mafia value for victory evaluation.

    Normal Mafia-aligned players count as one.

    Don counts as two effective Mafia, including when Don is the
    player's current role after a role transformation.
    """

    if player.current_alignment != "MAFIA":
        return 0

    if player.current_role == "don":
        return 2

    return 1


def _build_victory_players(
    state: RuntimeGameState,
) -> tuple[VictoryPlayer, ...]:
    """Convert runtime player state into victory-evaluation state."""

    return tuple(
        VictoryPlayer(
            player_id=player.player_id,
            alignment=player.current_alignment or "NEUTRAL",
            alive=player.alive,
            in_game=player.in_game,
            effective_mafia_value=_effective_mafia_value(player),
        )
        for player in state.players.values()
    )


class GameOrchestrator:
    """
    Coordinate the high-level lifecycle of one runtime game.

    This class owns orchestration only.

    It does not:
    - resolve role powers,
    - resolve votes,
    - resolve deaths,
    - implement victory rules,
    - persist database records,
    - send network messages.

    Role assignment and victory evaluation are delegated to their
    dedicated systems.
    """

    def __init__(self, state: RuntimeGameState) -> None:
        self.state = state

    def _transition(
        self,
        new_phase: GamePhase,
        *,
        new_round_number: int | None = None,
    ) -> OrchestratorTransition:
        """Validate and apply one phase transition."""

        try:
            result = transition_phase(
                current=self.state.phase_state,
                new_phase=new_phase,
                new_round_number=new_round_number,
            )
        except PhaseTransitionError as exc:
            raise GameOrchestratorError(str(exc)) from exc

        new_state = _build_phase_state(result)

        try:
            set_phase_state(
                state=self.state,
                phase_state=new_state,
            )
        except GameStateError as exc:
            raise GameOrchestratorError(str(exc)) from exc

        return OrchestratorTransition(
            previous_phase=result.previous_phase,
            new_phase=result.new_phase,
            previous_round_number=result.previous_round_number,
            new_round_number=result.new_round_number,
        )

    def start_role_assignment(self) -> OrchestratorTransition:
        """
        Move a game from LOBBY to ROLE_ASSIGNMENT.

        Role assignment itself is handled separately.
        """

        return self._transition(GamePhase.ROLE_ASSIGNMENT)

    def setup_roles_and_start_round_zero(
        self,
        assignment_result: RoleAssignmentResult,
        role_config: RoleConfiguration,
        power_config: PowerConfiguration,
    ) -> OrchestratorTransition:
        """
        Apply validated roles and start Round 0 Day.

        The role assignment must match every currently active runtime
        player. Initial role state is created through RuntimeRoleSetup.

        Round 0 has all powers disabled. Power usage counts are preserved.

        The starting Mafia+Villager core size is recorded from the
        assignment result for later victory-check activation rules.
        """

        if self.state.phase_state.phase != GamePhase.ROLE_ASSIGNMENT:
            raise GameOrchestratorError(
                "Roles can only be initialized during ROLE_ASSIGNMENT."
            )

        starting_core_players = (
            len(assignment_result.mafia_role_ids)
            + len(assignment_result.villager_role_ids)
        )

        if starting_core_players <= 0:
            raise GameOrchestratorError(
                "Starting Mafia+Villager core must contain at least one player."
            )

        if self.state.starting_core_players is not None:
            raise GameOrchestratorError(
                "Starting Mafia+Villager core has already been recorded."
            )

        try:
            apply_role_assignment(
                state=self.state,
                assignment_result=assignment_result,
                role_config=role_config,
                power_config=power_config,
            )
        except RuntimeRoleSetupError as exc:
            raise GameOrchestratorError(str(exc)) from exc

        try:
            set_starting_core_players(
                state=self.state,
                starting_core_players=starting_core_players,
            )
            _disable_round_zero_powers(self.state)
        except GameStateError as exc:
            raise GameOrchestratorError(
                f"Failed to finalize Round 0 runtime setup: {exc}"
            ) from exc

        return self.start_round_zero_day()

    def start_round_zero_day(self) -> OrchestratorTransition:
        """
        Start Round 0 Day after role assignment.

        Round 0 is the initial discussion/vote day.
        """

        if self.state.phase_state.phase != GamePhase.ROLE_ASSIGNMENT:
            raise GameOrchestratorError(
                "Round 0 Day can only begin after ROLE_ASSIGNMENT."
            )

        return self._transition(
            GamePhase.DAY,
            new_round_number=0,
        )

    def start_night(self) -> OrchestratorTransition:
        """Move the current Day into Night.

        Round 0 is the initial special Day: powers are disabled there, but
        the first Night is still Round 0. Re-enable the assigned powers when
        Night begins without changing their usage counts.
        """

        if self.state.phase_state.phase != GamePhase.DAY:
            raise GameOrchestratorError(
                "Night can only begin after DAY."
            )

        if self.state.phase_state.round_number == 0:
            for player in self.state.players.values():
                if player.in_game and player.powers is not None:
                    player.powers = enable_all_powers(player.powers)

        return self._transition(GamePhase.NIGHT)

    def start_morning(self) -> OrchestratorTransition:
        """Move the current Night into Morning."""

        return self._transition(GamePhase.MORNING)

    def start_victory_check(self) -> OrchestratorTransition:
        """
        Move Morning into the victory-check phase.

        Actual victory evaluation is performed separately by
        resolve_victory_check().
        """

        return self._transition(GamePhase.VICTORY_CHECK)

    def resolve_victory_check(self) -> VictoryCheckResult:
        """
        Evaluate the current victory state and continue or end the game.

        This method must be called while the game is in VICTORY_CHECK.

        If no victory condition is met, the game advances to the next Day.

        If Villagers or Mafia have won, the game moves to GAME_OVER.
        """

        if self.state.phase_state.phase != GamePhase.VICTORY_CHECK:
            raise GameOrchestratorError(
                "Victory can only be resolved during VICTORY_CHECK."
            )

        starting_core_players = self.state.starting_core_players

        if starting_core_players is None:
            raise GameOrchestratorError(
                "Starting Mafia+Villager core has not been recorded."
            )

        victory_players = _build_victory_players(self.state)

        try:
            evaluation = VictoryResolver().resolve(
                players=victory_players,
                starting_core_players=starting_core_players,
            )
        except VictoryResolutionError as exc:
            raise GameOrchestratorError(str(exc)) from exc

        if evaluation.outcome in {
            VictoryOutcome.VILLAGER_WIN,
            VictoryOutcome.MAFIA_WIN,
        }:
            transition = self.end_game()
        else:
            transition = self.start_next_day()

        return VictoryCheckResult(
            evaluation=evaluation,
            transition=transition,
        )

    def start_next_day(self) -> OrchestratorTransition:
        """
        Start the next daytime round after a non-winning victory check.

        The phase transition system enforces the required +1 round change.
        Undertaker's one-time delayed return is applied at the beginning of
        the newly started day.
        """

        if self.state.phase_state.phase != GamePhase.VICTORY_CHECK:
            raise GameOrchestratorError(
                "The next Day can only begin after VICTORY_CHECK."
            )

        new_round_number = self.state.phase_state.round_number + 1
        self.state.metadata.pop("day_interruption_resolved", None)
        self.state.metadata.pop("day_interruption_pending", None)
        self.state.metadata.pop("day_interruption_requests", None)
        transition = self._transition(
            GamePhase.DAY,
            new_round_number=new_round_number,
        )

        for player in self.state.players.values():
            if player.current_role != "undertaker":
                continue
            if player.alive or not player.in_game:
                continue
            statuses = dict(player.statuses or {}) if isinstance(player.statuses, dict) else {}
            return_round = statuses.get("undertaker_return_round")
            if return_round != new_round_number:
                continue
            if statuses.get("undertaker_return_used"):
                continue

            player.alive = True
            player.death_info = None
            player.current_role = "normal_villager"
            player.current_alignment = "VILLAGER"
            player.team = "VILLAGER"
            player.powers = {}
            statuses.pop("undertaker_return_round", None)
            statuses["undertaker_return_used"] = True
            player.statuses = statuses
            history = list(player.role_history or [])
            history.append({
                "role": "normal_villager",
                "source": "UNDERTAKER_RETURN",
            })
            player.role_history = history
            self.state.metadata.setdefault("role_transformations", []).append({
                "player_id": player.player_id,
                "from_role": "undertaker",
                "to_role": "normal_villager",
                "source": "UNDERTAKER_RETURN",
                "round_number": new_round_number,
            })

        # Dark Templar's survival condition is deliberately simple: the
        # player must still be alive at the beginning of Round 6 Day.
        # Earlier voteouts, deaths, or normal lifecycle removal therefore
        # prevent the transformation entirely.
        if new_round_number == 6:
            for player in self.state.players.values():
                if player.current_role != "dark_templar":
                    continue
                if not player.alive or not player.in_game:
                    continue

                player.current_role = "suicide_bomber"
                player.current_alignment = "MAFIA"
                player.team = "GROUP_MAFIA"
                player.powers = {
                    "suicide_bomber": {
                        "enabled": True,
                        "kind": "ACTIVE",
                        "usage": "ONCE",
                        "uses_remaining": 1,
                    }
                }
                history = list(player.role_history or [])
                history.append({
                    "role": "suicide_bomber",
                    "source": "DARK_TEMPLAR_SURVIVAL",
                })
                player.role_history = history
                self.state.metadata.setdefault("role_transformations", []).append({
                    "player_id": player.player_id,
                    "from_role": "dark_templar",
                    "to_role": "suicide_bomber",
                    "source": "DARK_TEMPLAR_SURVIVAL",
                    "round_number": new_round_number,
                })

        return transition

    def pause(self) -> OrchestratorTransition:
        """Pause the current resumable phase."""

        if self.state.phase_state.phase in {
            GamePhase.PAUSED,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            raise GameOrchestratorError(
                f"Cannot pause from "
                f"{self.state.phase_state.phase.value}."
            )

        return self._transition(GamePhase.PAUSED)

    def resume(self) -> OrchestratorTransition:
        """Resume the exact phase from which the game was paused."""

        if self.state.phase_state.phase != GamePhase.PAUSED:
            raise GameOrchestratorError(
                "Game is not currently paused."
            )

        paused_from = self.state.phase_state.paused_from

        if paused_from is None:
            raise GameOrchestratorError(
                "Paused game has no recorded source phase."
            )

        return self._transition(paused_from)

    def end_game(self) -> OrchestratorTransition:
        """Move the game into GAME_OVER."""

        if self.state.phase_state.phase in {
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            raise GameOrchestratorError(
                f"Game is already terminal in "
                f"{self.state.phase_state.phase.value}."
            )

        return self._transition(GamePhase.GAME_OVER)

    def cancel_game(self) -> OrchestratorTransition:
        """Cancel the game from a non-terminal phase."""

        if self.state.phase_state.phase in {
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            raise GameOrchestratorError(
                f"Game is already terminal in "
                f"{self.state.phase_state.phase.value}."
            )

        return self._transition(GamePhase.CANCELLED)

    def current_phase(self) -> GamePhase:
        """Return the current runtime phase."""

        return self.state.phase_state.phase

    def current_round(self) -> int:
        """Return the current runtime round number."""
        
        return self.state.phase_state.round_number