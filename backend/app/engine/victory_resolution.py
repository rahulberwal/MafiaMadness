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
    Determine when the small-game victory checker becomes active.

    Starting core > 13  -> activate at 10 or fewer.
    Starting core <= 13 -> activate at 7 or fewer.
    """

    if starting_core_players <= 0:
        raise VictoryResolutionError(
            "Starting core player count must be positive."
        )

    if starting_core_players > 13:
        return 10

    return 7


def evaluate_victory(
    players: list[VictoryPlayer] | tuple[VictoryPlayer, ...],
    starting_core_players: int,
) -> VictoryEvaluation:
    """
    Evaluate the locked Mafia/Villager victory conditions.

    Neutrals are excluded from the effective core.

    Villagers win when all effective Mafia are gone.

    Mafia wins when living Villagers are less than or equal to
    three times the effective living Mafia.

    The ratio check is activated only when the remaining
    Mafia + Villager core reaches the configured threshold.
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

    starting_mafia_count = sum(
        1
        for player in normalized_players
        if player.alignment == "MAFIA"
    )

    starting_villager_count = sum(
        1
        for player in normalized_players
        if player.alignment == "VILLAGER"
    )

    if starting_mafia_count + starting_villager_count > starting_core_players:
        raise VictoryResolutionError(
            "Current Mafia/Villager count cannot exceed "
            "the declared starting core player count."
        )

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

    check_activated = living_core_players <= activation_threshold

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
        check_activated
        and living_villagers <= 3 * living_mafia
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