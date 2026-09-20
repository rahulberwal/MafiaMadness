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


def test_mafia_ratio_does_not_activate_above_threshold():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        mafia("m3"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
        villager("v7"),
        villager("v8"),
        villager("v9"),
        villager("v10"),
        villager("v11"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_core_players == 14
    assert result.activation_threshold == 10
    assert result.check_activated is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_large_game_ratio_activates_at_ten_core_players():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
        villager("v7"),
        villager("v8"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_core_players == 10
    assert result.activation_threshold == 10
    assert result.check_activated is True
    assert result.mafia_ratio_met is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_large_game_ratio_does_not_win_when_villagers_exceed_three_times_mafia():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
        villager("v7"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_core_players == 9
    assert result.check_activated is True
    assert result.mafia_ratio_met is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_exact_three_to_one_ratio_means_mafia_win():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 1
    assert result.living_villagers == 3
    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_below_three_to_one_ratio_means_mafia_win():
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
    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_above_three_to_one_ratio_continues():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 1
    assert result.living_villagers == 4
    assert result.mafia_ratio_met is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_small_game_activates_at_seven_or_fewer():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
    ]

    result = resolver.resolve(players, starting_core_players=13)

    assert result.living_core_players == 7
    assert result.activation_threshold == 7
    assert result.check_activated is True


def test_small_game_does_not_activate_above_seven():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
    ]

    result = resolver.resolve(players, starting_core_players=13)

    assert result.living_core_players == 8
    assert result.activation_threshold == 7
    assert result.check_activated is False
    assert result.outcome == VictoryOutcome.CONTINUE


def test_starting_core_fourteen_uses_ten_threshold():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
    ]

    result = resolver.resolve(players, starting_core_players=14)

    assert result.living_core_players == 8
    assert result.activation_threshold == 10
    assert result.check_activated is True


def test_don_counts_as_two_effective_mafia():
    resolver = VictoryResolver()

    players = [
        mafia("don", value=2),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4"),
        villager("v5"),
        villager("v6"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 2
    assert result.living_villagers == 6
    assert result.living_core_players == 8
    assert result.mafia_ratio_met is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_neutrals_are_excluded_from_core_count():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        neutral("n1"),
        neutral("n2"),
        neutral("n3"),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 1
    assert result.living_villagers == 3
    assert result.living_core_players == 4
    assert result.outcome == VictoryOutcome.MAFIA_WIN


def test_dead_players_are_excluded():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        mafia("m2", alive=False),
        villager("v1"),
        villager("v2"),
        villager("v3"),
        villager("v4", alive=False),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 1
    assert result.living_villagers == 3
    assert result.living_core_players == 4


def test_removed_players_are_excluded():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3", in_game=False),
    ]

    result = resolver.resolve(players, starting_core_players=20)

    assert result.living_mafia == 1
    assert result.living_villagers == 2
    assert result.living_core_players == 3


def test_mafia_ratio_is_not_checked_before_activation():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
    ]

    result = resolver.resolve(players, starting_core_players=14)

    assert result.living_core_players == 4
    assert result.activation_threshold == 10
    assert result.check_activated is True
    assert result.outcome == VictoryOutcome.MAFIA_WIN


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


def test_current_players_cannot_exceed_starting_core():
    resolver = VictoryResolver()

    players = [
        mafia("m1"),
        villager("v1"),
        villager("v2"),
        villager("v3"),
    ]

    with pytest.raises(VictoryResolutionError):
        resolver.resolve(players, starting_core_players=3)


def test_zero_starting_core_is_rejected():
    resolver = VictoryResolver()

    with pytest.raises(VictoryResolutionError):
        resolver.resolve([], starting_core_players=0)


print("Victory resolution tests completed.")