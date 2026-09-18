from app.engine.mafia_vote_resolution import (
    MafiaVotePlayer,
    MafiaVoteSubmission,
    MafiaVoteResolutionError,
    resolve_group_mafia_kill,
)


players = {
    "m1": MafiaVotePlayer("m1", True, True, "GROUP_MAFIA"),
    "m2": MafiaVotePlayer("m2", True, True, "GROUP_MAFIA"),
    "dead_m": MafiaVotePlayer("dead_m", False, True, "GROUP_MAFIA"),
    "out_m": MafiaVotePlayer("out_m", True, False, "GROUP_MAFIA"),
    "v1": MafiaVotePlayer("v1", True, True, "VILLAGER"),
    "v2": MafiaVotePlayer("v2", True, True, "VILLAGER"),
    "dead_v": MafiaVotePlayer("dead_v", False, True, "VILLAGER"),
}


def expect_error(name, function):
    try:
        function()
    except MafiaVoteResolutionError:
        print(name, "PASS")
        return

    print(name, "FAIL - expected MafiaVoteResolutionError")


expect_error(
    "outsider_voter",
    lambda: resolve_group_mafia_kill(
        players,
        [MafiaVoteSubmission("v1", "v2")],
    ),
)

expect_error(
    "mafia_target",
    lambda: resolve_group_mafia_kill(
        players,
        [MafiaVoteSubmission("m1", "m2")],
    ),
)

expect_error(
    "dead_voter",
    lambda: resolve_group_mafia_kill(
        players,
        [MafiaVoteSubmission("dead_m", "v1")],
    ),
)

expect_error(
    "inactive_voter",
    lambda: resolve_group_mafia_kill(
        players,
        [MafiaVoteSubmission("out_m", "v1")],
    ),
)

expect_error(
    "dead_target",
    lambda: resolve_group_mafia_kill(
        players,
        [MafiaVoteSubmission("m1", "dead_v")],
    ),
)

expect_error(
    "duplicate_voter",
    lambda: resolve_group_mafia_kill(
        players,
        [
            MafiaVoteSubmission("m1", "v1"),
            MafiaVoteSubmission("m1", "v2"),
        ],
    ),
)

expect_error(
    "tie_without_second_round",
    lambda: resolve_group_mafia_kill(
        players,
        [
            MafiaVoteSubmission("m1", "v1"),
            MafiaVoteSubmission("m2", "v2"),
        ],
    ),
)

expect_error(
    "second_round_wrong_target",
    lambda: resolve_group_mafia_kill(
        players,
        [
            MafiaVoteSubmission("m1", "v1"),
            MafiaVoteSubmission("m2", "v2"),
        ],
        [
            MafiaVoteSubmission("m1", "dead_v"),
            MafiaVoteSubmission("m2", "v1"),
        ],
    ),
)