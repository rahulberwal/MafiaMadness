from app.engine.day_vote_resolution import (
    DayVotePlayer,
    DayVoteCandidateState,
    DayVoteResolutionError,
    apply_survivor_replacement,
)


players = {
    "survivor": DayVotePlayer(
        "survivor",
        True,
        True,
        "survivor",
    ),
    "player_b": DayVotePlayer(
        "player_b",
        True,
        True,
        "villager",
    ),
    "player_c": DayVotePlayer(
        "player_c",
        True,
        True,
        "villager",
    ),
    "dead": DayVotePlayer(
        "dead",
        False,
        True,
        "villager",
    ),
    "left": DayVotePlayer(
        "left",
        True,
        False,
        "villager",
    ),
}


def check(name, condition):
    if condition:
        print(name, "PASS")
    else:
        print(name, "FAIL")


def expect_error(name, function):
    try:
        function()
    except DayVoteResolutionError:
        print(name, "PASS")
    else:
        print(name, "FAIL - expected DayVoteResolutionError")


# ---------------------------------------------------------
# 1. Survivor in Top Group can replace themselves
# ---------------------------------------------------------

result = apply_survivor_replacement(
    players=players,
    top_group_ids=("survivor", "player_b"),
    survivor_id="survivor",
    replacement_id="player_c",
)

check(
    "survivor_can_replace_self",
    result.survivor_id == "survivor"
    and result.replacement_id == "player_c"
    and result.final_candidate_ids == ("player_c", "player_b"),
)


# ---------------------------------------------------------
# 2. Replacement takes Survivor's final-vote position
# ---------------------------------------------------------

check(
    "replacement_takes_survivor_slot",
    result.original_candidate_ids == ("survivor", "player_b")
    and result.final_candidate_ids[0] == "player_c"
    and "survivor" not in result.final_candidate_ids,
)


# ---------------------------------------------------------
# 3. Survivor cannot replace themselves with themselves
# ---------------------------------------------------------

expect_error(
    "survivor_self_replacement_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="survivor",
    ),
)


# ---------------------------------------------------------
# 4. Dead replacement rejected
# ---------------------------------------------------------

expect_error(
    "dead_replacement_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="dead",
    ),
)


# ---------------------------------------------------------
# 5. Removed replacement rejected
# ---------------------------------------------------------

expect_error(
    "removed_replacement_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="left",
    ),
)


# ---------------------------------------------------------
# 6. Lawyer-protected replacement rejected
# ---------------------------------------------------------

lawyer_state = DayVoteCandidateState(
    lawyer_protected_id="player_c",
)

expect_error(
    "lawyer_protected_replacement_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="player_c",
        candidate_state=lawyer_state,
    ),
)


# ---------------------------------------------------------
# 7. Player who is not Survivor cannot use replacement
# ---------------------------------------------------------

expect_error(
    "non_survivor_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="player_b",
        replacement_id="player_c",
    ),
)


# ---------------------------------------------------------
# 8. Survivor must actually be in Top Group
# ---------------------------------------------------------

expect_error(
    "survivor_not_in_top_group_rejected",
    lambda: apply_survivor_replacement(
        players=players,
        top_group_ids=("player_b", "player_c"),
        survivor_id="survivor",
        replacement_id="player_c",
    ),
)


# ---------------------------------------------------------
# 9. Dead Survivor cannot use replacement
# ---------------------------------------------------------

dead_survivor_players = {
    **players,
    "survivor": DayVotePlayer(
        "survivor",
        False,
        True,
        "survivor",
    ),
}

expect_error(
    "dead_survivor_rejected",
    lambda: apply_survivor_replacement(
        players=dead_survivor_players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="player_c",
    ),
)


# ---------------------------------------------------------
# 10. Lawyer protection does not affect Survivor's own
#     Top Group status; it blocks the replacement target
# ---------------------------------------------------------

lawyer_other_state = DayVoteCandidateState(
    lawyer_protected_id="player_b",
)

result = apply_survivor_replacement(
    players=players,
    top_group_ids=("survivor", "player_b"),
    survivor_id="survivor",
    replacement_id="player_c",
    candidate_state=lawyer_other_state,
)

check(
    "lawyer_protection_only_blocks_protected_replacement",
    result.final_candidate_ids == ("player_c", "player_b"),
)


print("Survivor replacement tests completed.")