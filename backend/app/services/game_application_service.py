from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.config.power_models import PowerConfiguration
from app.config.role_models import RoleConfiguration
from app.engine.game_orchestrator import (
    GameOrchestrator,
    GameOrchestratorError,
    OrchestratorTransition,
    VictoryCheckResult,
)
from app.engine.game_state import RuntimeGameState, validate_runtime_game_state
from app.engine.phase_transition import GamePhase
from app.engine.role_assignment import RoleAssignmentResult
from app.services.game_persistence import GamePersistence


class GameApplicationServiceError(Exception):
    """Raised when a high-level game application operation fails."""


@dataclass(frozen=True)
class GameTransitionResponse:
    """
    Application-level response for one lifecycle transition.

    The runtime state remains owned by the supplied RuntimeGameState.
    """

    transition: OrchestratorTransition


@dataclass(frozen=True)
class GameSetupResponse:
    """
    Application-level response for initial role setup.

    The contained transition represents ROLE_ASSIGNMENT -> DAY Round 0.
    """

    transition: OrchestratorTransition
    starting_core_players: int


@dataclass(frozen=True)
class GameVictoryResponse:
    """
    Application-level response for one victory-check operation.
    """

    result: VictoryCheckResult


class GameApplicationService:
    """
    High-level application service for one MafiaMadness game.

    Responsibilities:

    - coordinate GameOrchestrator lifecycle operations
    - synchronize runtime state with persistence
    - record explicit lifecycle events
    - expose application-level responses
    - preserve caller-controlled transaction boundaries

    This service does not:

    - resolve player powers
    - resolve votes
    - resolve deaths
    - send network messages
    - commit or rollback database transactions
    """

    def __init__(
        self,
        session: Session,
        state: RuntimeGameState,
    ) -> None:
        validate_runtime_game_state(state)

        self.session = session
        self.state = state
        self.orchestrator = GameOrchestrator(state)
        self.persistence = GamePersistence(session)

    def _synchronize(self) -> None:
        """
        Persist the current runtime game state.

        The caller owns the database transaction.
        """

        try:
            self.persistence.synchronize_state(self.state)
        except Exception as exc:
            raise GameApplicationServiceError(
                "Failed to synchronize runtime game state."
            ) from exc

    def _record_round_started_if_day(
        self,
        transition: OrchestratorTransition,
    ) -> None:
        """
        Record a round-start event when a transition enters Day.
        """

        if transition.new_phase != GamePhase.DAY:
            return

        self.persistence.record_round_started(self.state)

    def start_role_assignment(self) -> GameTransitionResponse:
        """
        Move the game from LOBBY to ROLE_ASSIGNMENT.
        """

        self._require_phase(GamePhase.LOBBY)

        try:
            transition = self.orchestrator.start_role_assignment()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def setup_roles_and_start_round_zero(
        self,
        assignment_result: RoleAssignmentResult,
        role_config: RoleConfiguration,
        power_config: PowerConfiguration,
    ) -> GameSetupResponse:
        """
        Apply the role assignment and start Round 0 Day.

        Role-assignment events are recorded after the orchestrator
        successfully applies the assignment.
        """

        self._require_phase(GamePhase.ROLE_ASSIGNMENT)

        try:
            transition = (
                self.orchestrator.setup_roles_and_start_round_zero(
                    assignment_result=assignment_result,
                    role_config=role_config,
                    power_config=power_config,
                )
            )
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        for assignment in assignment_result.assignments:
            self.persistence.record_role_assigned(
                state=self.state,
                player_id=assignment.player_id,
                role_id=assignment.role_id,
            )

        self._record_round_started_if_day(transition)

        starting_core_players = self.state.starting_core_players

        if starting_core_players is None:
            raise GameApplicationServiceError(
                "Role setup completed without a starting core count."
            )

        return GameSetupResponse(
            transition=transition,
            starting_core_players=starting_core_players,
        )

    def start_night(self) -> GameTransitionResponse:
        """
        Move the current Day into Night.
        """

        self._require_phase(GamePhase.DAY)

        try:
            transition = self.orchestrator.start_night()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def start_morning(self) -> GameTransitionResponse:
        """
        Move the current Night into Morning.
        """

        self._require_phase(GamePhase.NIGHT)

        try:
            transition = self.orchestrator.start_morning()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def start_victory_check(self) -> GameTransitionResponse:
        """
        Move Morning into VICTORY_CHECK.

        Morning effects/announcements are expected to have completed
        before this application operation is called.
        """

        self._require_phase(GamePhase.MORNING)

        try:
            transition = self.orchestrator.start_victory_check()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def resolve_victory_check(self) -> GameVictoryResponse:
        """
        Evaluate victory conditions and continue to the next Day or
        end the game.
        """

        self._require_phase(GamePhase.VICTORY_CHECK)

        try:
            result = self.orchestrator.resolve_victory_check()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        if result.evaluation.outcome.value != "CONTINUE":
            self.persistence.record_victory_declared(
                state=self.state,
                outcome=result.evaluation.outcome.value,
                data={
                    "starting_core_players": (
                        self.state.starting_core_players
                    ),
                },
            )

        self._record_round_started_if_day(
            result.transition,
        )

        return GameVictoryResponse(
            result=result,
        )

    def pause(self) -> GameTransitionResponse:
        """
        Pause the current game.
        """

        self._require_not_terminal()

        try:
            transition = self.orchestrator.pause()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def resume(self) -> GameTransitionResponse:
        """
        Resume a previously paused game.
        """

        self._require_phase(GamePhase.PAUSED)

        try:
            transition = self.orchestrator.resume()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        self._record_round_started_if_day(transition)

        return GameTransitionResponse(
            transition=transition,
        )

    def end_game(self) -> GameTransitionResponse:
        """
        Explicitly end the current game.
        """

        self._require_not_terminal()

        try:
            transition = self.orchestrator.end_game()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def cancel_game(self) -> GameTransitionResponse:
        """
        Cancel the current game.
        """

        self._require_not_terminal()

        try:
            transition = self.orchestrator.cancel_game()
        except GameOrchestratorError as exc:
            raise GameApplicationServiceError(str(exc)) from exc

        self._synchronize()

        return GameTransitionResponse(
            transition=transition,
        )

    def current_phase(self) -> GamePhase:
        """Return the current runtime game phase."""

        return self.orchestrator.current_phase()

    def current_round(self) -> int:
        """Return the current runtime round number."""

        return self.orchestrator.current_round()

    def _require_phase(
        self,
        expected_phase: GamePhase,
    ) -> None:
        """Require one exact current phase."""

        actual_phase = self.state.phase_state.phase

        if actual_phase != expected_phase:
            raise GameApplicationServiceError(
                f"Operation requires phase "
                f"'{expected_phase.value}', but current phase is "
                f"'{actual_phase.value}'."
            )

    def _require_not_terminal(self) -> None:
        """Reject operations on already terminal games."""

        phase = self.state.phase_state.phase

        if phase in {
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            raise GameApplicationServiceError(
                f"Game is already terminal in '{phase.value}'."
            )