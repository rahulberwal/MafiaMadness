from dataclasses import dataclass
from enum import Enum


class VictoryResolutionError(Exception):
    """Raised when victory-state input is invalid."""


class VictoryOutcome(str, Enum):
    CONTINUE = "CONTINUE"
    VILLAGER_WIN = "VILLAGER_WIN"
    MAFIA_WIN = "MAFIA_WIN"


@dataclass(frozen=True)
class VictoryPlayer:
    """Minimal player state required for victory evaluation."""

    player_id: str
    alignment: str
    alive: bool = True
    in_game: bool = True
    effective_mafia_value: int = 0


@dataclass(frozen=True)
class VictoryEvaluation:
    """Result of evaluating the current Mafia/Villager population."""

    outcome: VictoryOutcome
    living_mafia: int
    living_villagers: int
    living_core_players: int
    check_activated: bool
    activation_threshold: int
    mafia_ratio_met: bool
    all_mafia_eliminated: bool


def _validate_player(player: VictoryPlayer) -> None:
    """Validate one player's victory-relevant state."""

    if not player.player_id:
        raise VictoryResolutionError(
            "Victory player must contain a player ID."
        )

    if player.alignment not in {
        "MAFIA",
        "VILLAGER",
        "NEUTRAL",
    }:
        raise VictoryResolutionError(
            f"Invalid player alignment: '{player.alignment}'."
        )

    if player.effective_mafia_value < 0:
        raise VictoryResolutionError(
            "Effective Mafia value cannot be negative."
        )

    if player.alignment == "MAFIA" and player.effective_mafia_value == 0:
        raise VictoryResolutionError(
            "Every Mafia player must have a positive effective Mafia value."
        )

    if player.alignment != "MAFIA" and player.effective_mafia_value != 0:
        raise VictoryResolutionError(
            "Only Mafia players may have an effective Mafia value."
        )


def _activation_threshold(starting_core_players: int) -> int:
    """
    Determine when the victory checker becomes active.

    The legacy activation threshold is retained as a response-field
    compatibility value only. It no longer gates the Mafia win rule.
    """

    if starting_core_players <= 0:
        raise VictoryResolutionError(
            "Starting core player count must be positive."
        )

    return 7


def evaluate_victory(
    players: list[VictoryPlayer] | tuple[VictoryPlayer, ...],
    starting_core_players: int,
) -> VictoryEvaluation:
    """
    Evaluate the locked Mafia/Villager victory conditions.

    Neutrals are excluded from the effective core.

    Villagers win when all effective Mafia are gone.

    Mafia wins only when either of these conditions is true:

    1. Effective living Mafia count is greater than or equal to the
       living Villager count.
    2. There is exactly 1 effective living Mafia and exactly 3 living
       Villagers (the explicit 1:3 exception).

    The legacy seven-player activation field is retained for API
    compatibility, but it does not gate the Mafia win decision.
    Transformations and conversions may legitimately change the current
    core population.
    """

    if starting_core_players <= 0:
        raise VictoryResolutionError(
            "Starting core player count must be positive."
        )

    normalized_players = tuple(players)

    seen_ids: set[str] = set()

    for player in normalized_players:
        _validate_player(player)

        if player.player_id in seen_ids:
            raise VictoryResolutionError(
                f"Duplicate player ID: '{player.player_id}'."
            )

        seen_ids.add(player.player_id)

    living_mafia = sum(
        player.effective_mafia_value
        for player in normalized_players
        if (
            player.alignment == "MAFIA"
            and player.alive
            and player.in_game
        )
    )

    living_villagers = sum(
        1
        for player in normalized_players
        if (
            player.alignment == "VILLAGER"
            and player.alive
            and player.in_game
        )
    )

    living_core_players = living_mafia + living_villagers

    activation_threshold = _activation_threshold(
        starting_core_players
    )

    # Kept as a compatibility/status field. The Mafia win rule itself
    # is no longer gated by the historical seven-player threshold.
    check_activated = True

    all_mafia_eliminated = living_mafia == 0

    if all_mafia_eliminated:
        return VictoryEvaluation(
            outcome=VictoryOutcome.VILLAGER_WIN,
            living_mafia=living_mafia,
            living_villagers=living_villagers,
            living_core_players=living_core_players,
            check_activated=check_activated,
            activation_threshold=activation_threshold,
            mafia_ratio_met=False,
            all_mafia_eliminated=True,
        )

    mafia_ratio_met = (
        living_mafia >= living_villagers
        or (living_mafia == 1 and living_villagers == 3)
    )

    if mafia_ratio_met:
        return VictoryEvaluation(
            outcome=VictoryOutcome.MAFIA_WIN,
            living_mafia=living_mafia,
            living_villagers=living_villagers,
            living_core_players=living_core_players,
            check_activated=True,
            activation_threshold=activation_threshold,
            mafia_ratio_met=True,
            all_mafia_eliminated=False,
        )

    return VictoryEvaluation(
        outcome=VictoryOutcome.CONTINUE,
        living_mafia=living_mafia,
        living_villagers=living_villagers,
        living_core_players=living_core_players,
        check_activated=check_activated,
        activation_threshold=activation_threshold,
        mafia_ratio_met=False,
        all_mafia_eliminated=False,
    )


class VictoryResolver:
    """Facade for evaluating the current victory state."""

    def resolve(
        self,
        players: list[VictoryPlayer] | tuple[VictoryPlayer, ...],
        starting_core_players: int,
    ) -> VictoryEvaluation:
        """Evaluate the current game victory conditions."""

        return evaluate_victory(
            players=players,
            starting_core_players=starting_core_players,
        )