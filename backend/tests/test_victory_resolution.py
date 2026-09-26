import pytest

from app.engine.victory_resolution import (
    VictoryOutcome,
    VictoryPlayer,
    VictoryResolutionError,
    VictoryResolver,
)


def mafia(
    player_id: str,
    value: int = 1,
    alive: bool = True,
    in_game: bool = True,
) -> VictoryPlayer:
    return VictoryPlayer(
        player_id=player_id,
        alignment="MAFIA",
        alive=alive,
        in_game=in_game,
        effective_mafia_value=value,
    )


def villager(
    player_id: str,
    alive: bool = True,
    in_game: bool = True,
) -> VictoryPlayer:
    return VictoryPlayer(
        player_id=player_id,
        alignment="VILLAGER",
        alive=alive,
        in_game=in_game,
        effective_mafia_value=0,
    )


def neutral(
    player_id: str,
    alive: bool = True,
    in_game: bool = True,
) -> VictoryPlayer:
    return VictoryPlayer(
        player_id=player_id,
        alignment="NEUTRAL",
        alive=alive,
        in_game=in_game,
        effective_mafia_value=0,
    )


def test_all_mafia_eliminated_means_villager_win():
    resolver = VictoryResolver()

    players = [
        mafia("m1", alive=False),
        villager("v1"),
        villager("v2"),
    ]

    result = resolver.resolve(players, starting_core_players=3)

    assert result.outcome == VictoryOutcome.VILLAGER_WIN
    assert result.living_mafia == 0
    assert result.living_villagers == 2
    assert result.all_mafia_eliminated is True


def test_mafia_does_not_win_when_mafia_are_outnumbered_except_exact_one_to_three():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 2
    assert result.living_villagers == 5
    assert result.mafia_ratio_met is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_mafia_wins_when_mafia_equal_villagers():
    resolver = VictoryResolver()

    players = [mafia("m1"), mafia("m2"), villager("v1"), villager("v2")]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_mafia_wins_when_mafia_outnumber_villagers():
    resolver = VictoryResolver()

    players = [mafia("m1"), mafia("m2"), mafia("m3"), villager("v1"), villager("v2")]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_exact_one_to_three_ratio_is_the_only_outnumbered_exception():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), villager("v1"), villager("v2"), villager("v3")],
        starting_core_players=20,
    )

    assert result.living_mafia == 1
    assert result.living_villagers == 3
    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_one_to_four_does_not_win():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), villager("v1"), villager("v2"), villager("v3"), villager("v4")],
        starting_core_players=20,
    )

    assert result.mafia_ratio_met is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_rule_is_not_gated_by_seven_player_threshold():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), mafia("m2"), villager("v1"), villager("v2")],
        starting_core_players=20,
    )

    assert result.living_core_players == 4
    assert result.outcome == VictoryOutcome.MAFIA_WIN
    assert result.mafia_ratio_met is True


def test_don_effective_value_counts_for_mafia_vs_villagers_rule():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("don", value=2), villager("v1"), villager("v2")],
        starting_core_players=20,
    )

    assert result.living_mafia == 2
    assert result.living_villagers == 2
    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_neutrals_do_not_count_for_mafia_vs_villagers_rule():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), villager("v1"), villager("v2"), villager("v3"), neutral("n1"), neutral("n2")],
        starting_core_players=20,
    )

    assert result.living_core_players == 4
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_dead_players_are_excluded_from_mafia_vs_villagers_rule():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), mafia("m2", alive=False), villager("v1"), villager("v2"), villager("v3")],
        starting_core_players=20,
    )

    assert result.living_mafia == 1
    assert result.living_villagers == 3
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_removed_players_are_excluded_from_mafia_vs_villagers_rule():
    resolver = VictoryResolver()

    result = resolver.resolve(
        [mafia("m1"), villager("v1"), villager("v2"), villager("v3", in_game=False)],
        starting_core_players=20,
    )

    assert result.living_mafia == 1
    assert result.living_villagers == 2
    assert result.outcome == VictoryOutcome.CONTINUE


def test_duplicate_player_ids_are_rejected():
    resolver = VictoryResolver()

    players = [
        mafia("duplicate"),
        villager("duplicate"),
    ]

    with pytest.raises(VictoryResolutionError):
        resolver.resolve(players, starting_core_players=10)


def test_invalid_alignment_is_rejected():
    resolver = VictoryResolver()

    player = VictoryPlayer(
        player_id="p1",
        alignment="UNKNOWN",
    )

    with pytest.raises(VictoryResolutionError):
        resolver.resolve([player], starting_core_players=10)


def test_non_mafia_cannot_have_effective_mafia_value():
    resolver = VictoryResolver()

    player = VictoryPlayer(
        player_id="v1",
        alignment="VILLAGER",
        effective_mafia_value=2,
    )

    with pytest.raises(VictoryResolutionError):
        resolver.resolve([player], starting_core_players=10)


def test_mafia_must_have_positive_effective_value():
    resolver = VictoryResolver()

    player = VictoryPlayer(
        player_id="m1",
        alignment="MAFIA",
        effective_mafia_value=0,
    )

    with pytest.raises(VictoryResolutionError):
        resolver.resolve([player], starting_core_players=10)


def test_current_core_can_exceed_starting_baseline_after_transformation():
    resolver = VictoryResolver()

    # The starting core is a setup baseline, not a permanent population cap.
    # Role conversion/transformation mechanics may legitimately increase the
    # number of current Mafia/Villager-aligned players.
    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
    ]

    evaluation = resolver.resolve(players, starting_core_players=3)

    assert evaluation.outcome == VictoryOutcome.MAFIA_WIN


def test_converter_transformation_does_not_redefine_starting_core_baseline():
    resolver = VictoryResolver()

    # Setup baseline was three Mafia/Villager players. A Converter can change
    # alignment/power ownership during play, but the historical baseline used
    # for victory activation must remain three.
    players = [
        mafia("converter"),
        mafia("m1"),
        villager("v1"),
        villager("v2"),
    ]

    evaluation = resolver.resolve(players, starting_core_players=3)

    assert evaluation.living_core_players == 4
    assert evaluation.activation_threshold == 7


def test_thorne_transformation_does_not_redefine_starting_core_baseline():
    resolver = VictoryResolver()

    # Thorne may adopt the target's role/alignment after a successful kill.
    # The setup baseline remains historical metadata rather than a current
    # Mafia/Villager population cap.
    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
    ]

    evaluation = resolver.resolve(players, starting_core_players=3)

    assert evaluation.living_core_players == 4
    assert evaluation.activation_threshold == 7


def test_zero_starting_core_is_rejected():
    resolver = VictoryResolver()

    with pytest.raises(VictoryResolutionError):
        resolver.resolve([], starting_core_players=0)


print("Victory resolution tests completed.")