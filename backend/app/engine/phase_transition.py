from dataclasses import dataclass
from enum import Enum


class PhaseTransitionError(Exception):
    """Raised when an invalid game phase transition is requested."""


class GamePhase(str, Enum):
    LOBBY = "LOBBY"
    ROLE_ASSIGNMENT = "ROLE_ASSIGNMENT"
    DAY = "DAY"
    NIGHT = "NIGHT"
    MORNING = "MORNING"
    VICTORY_CHECK = "VICTORY_CHECK"
    PAUSED = "PAUSED"
    GAME_OVER = "GAME_OVER"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class PhaseState:
    """
    Runtime phase state for one game.

    Round number is kept separately from phase because multiple phases
    belong to the same round.
    """

    phase: GamePhase
    round_number: int
    paused_from: GamePhase | None = None


@dataclass(frozen=True)
class PhaseTransitionResult:
    """Result of one validated phase transition."""

    previous_phase: GamePhase
    new_phase: GamePhase
    previous_round_number: int
    new_round_number: int
    paused_from: GamePhase | None = None


# Normal forward transitions.
_ALLOWED_TRANSITIONS: dict[GamePhase, frozenset[GamePhase]] = {
    GamePhase.LOBBY: frozenset(
        {
            GamePhase.ROLE_ASSIGNMENT,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.ROLE_ASSIGNMENT: frozenset(
        {
            GamePhase.DAY,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.DAY: frozenset(
        {
            GamePhase.NIGHT,
            GamePhase.PAUSED,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.NIGHT: frozenset(
        {
            GamePhase.MORNING,
            GamePhase.PAUSED,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.MORNING: frozenset(
        {
            GamePhase.VICTORY_CHECK,
            GamePhase.PAUSED,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.VICTORY_CHECK: frozenset(
        {
            GamePhase.DAY,
            GamePhase.GAME_OVER,
            GamePhase.PAUSED,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.PAUSED: frozenset(
        {
            GamePhase.LOBBY,
            GamePhase.ROLE_ASSIGNMENT,
            GamePhase.DAY,
            GamePhase.NIGHT,
            GamePhase.MORNING,
            GamePhase.VICTORY_CHECK,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }
    ),
    GamePhase.GAME_OVER: frozenset(),
    GamePhase.CANCELLED: frozenset(),
}


def _validate_phase_state(state: PhaseState) -> None:
    """Validate the basic structure of a phase state."""

    if state.round_number < 0:
        raise PhaseTransitionError(
            "Round number cannot be negative."
        )

    if state.phase == GamePhase.PAUSED:
        if state.paused_from is None:
            raise PhaseTransitionError(
                "PAUSED state must record the phase it was paused from."
            )

        if state.paused_from in {
            GamePhase.PAUSED,
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            raise PhaseTransitionError(
                "PAUSED state cannot originate from an invalid resumable phase."
            )

    elif state.paused_from is not None:
        raise PhaseTransitionError(
            "Only PAUSED state may contain paused_from."
        )


def _validate_round_transition(
    current: PhaseState,
    new_phase: GamePhase,
    new_round_number: int,
) -> None:
    """Validate round-number changes for a phase transition."""

    if new_round_number < 0:
        raise PhaseTransitionError(
            "Round number cannot be negative."
        )

    if current.phase == GamePhase.PAUSED:
        if current.paused_from != new_phase:
            raise PhaseTransitionError(
                f"Paused game can only resume into the phase it was "
                f"paused from: {current.paused_from.value}."
            )

        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "Resuming a paused phase cannot change the round number."
            )

        return

    if new_phase == GamePhase.DAY:
        if current.phase == GamePhase.ROLE_ASSIGNMENT:
            if new_round_number != 0:
                raise PhaseTransitionError(
                    "The first DAY must begin at Round 0."
                )

        elif current.phase == GamePhase.VICTORY_CHECK:
            if new_round_number != current.round_number + 1:
                raise PhaseTransitionError(
                    "A new DAY after VICTORY_CHECK must advance "
                    "the round number by exactly one."
                )

    elif new_phase == GamePhase.NIGHT:
        if current.phase != GamePhase.DAY:
            raise PhaseTransitionError(
                "NIGHT can only begin after DAY."
            )

        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "DAY to NIGHT cannot change the round number."
            )

    elif new_phase == GamePhase.MORNING:
        if current.phase != GamePhase.NIGHT:
            raise PhaseTransitionError(
                "MORNING can only begin after NIGHT."
            )

        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "NIGHT to MORNING cannot change the round number."
            )

    elif new_phase == GamePhase.VICTORY_CHECK:
        if current.phase != GamePhase.MORNING:
            raise PhaseTransitionError(
                "VICTORY_CHECK can only begin after MORNING."
            )

        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "MORNING to VICTORY_CHECK cannot change the round number."
            )

    elif new_phase == GamePhase.GAME_OVER:
        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "GAME_OVER cannot change the round number."
            )

    elif new_phase == GamePhase.CANCELLED:
        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "CANCELLED cannot change the round number."
            )

    elif new_phase == GamePhase.PAUSED:
        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "PAUSED cannot change the round number."
            )

    elif new_phase == GamePhase.ROLE_ASSIGNMENT:
        if current.phase != GamePhase.LOBBY:
            raise PhaseTransitionError(
                "ROLE_ASSIGNMENT can only begin from LOBBY."
            )

        if new_round_number != 0:
            raise PhaseTransitionError(
                "ROLE_ASSIGNMENT must use Round 0."
            )

    elif new_phase == GamePhase.LOBBY:
        if current.phase != GamePhase.PAUSED:
            raise PhaseTransitionError(
                "Only a paused game may return to LOBBY."
            )

        if current.paused_from != GamePhase.LOBBY:
            raise PhaseTransitionError(
                "Returning to LOBBY requires the game to have "
                "been paused during LOBBY."
            )

        if new_round_number != current.round_number:
            raise PhaseTransitionError(
                "Returning to LOBBY cannot change the round number."
            )


def transition_phase(
    current: PhaseState,
    new_phase: GamePhase,
    *,
    new_round_number: int | None = None,
) -> PhaseTransitionResult:
    """
    Validate and resolve one phase transition.

    This function does not mutate the supplied state.
    """

    _validate_phase_state(current)

    if not isinstance(new_phase, GamePhase):
        raise PhaseTransitionError(
            "New phase is invalid."
        )

    allowed = _ALLOWED_TRANSITIONS.get(
        current.phase,
        frozenset(),
    )

    if new_phase not in allowed:
        raise PhaseTransitionError(
            f"Invalid phase transition: "
            f"{current.phase.value} -> {new_phase.value}."
        )

    if new_round_number is None:
        new_round_number = current.round_number

    _validate_round_transition(
        current=current,
        new_phase=new_phase,
        new_round_number=new_round_number,
    )

    paused_from = None

    if new_phase == GamePhase.PAUSED:
        paused_from = current.phase

    elif current.phase == GamePhase.PAUSED:
        paused_from = None

    return PhaseTransitionResult(
        previous_phase=current.phase,
        new_phase=new_phase,
        previous_round_number=current.round_number,
        new_round_number=new_round_number,
        paused_from=paused_from,
    )


class PhaseTransitionResolver:
    """Facade for validating game phase transitions."""

    def resolve(
        self,
        current: PhaseState,
        new_phase: GamePhase,
        *,
        new_round_number: int | None = None,
    ) -> PhaseTransitionResult:
        """Resolve one validated phase transition."""

        return transition_phase(
            current=current,
            new_phase=new_phase,
            new_round_number=new_round_number,
        )