from app.engine.day_vote_resolution import (
    DayVotePlayer,
    DayVoteSubmission,
    DayVoteCandidateState,
    DayVoteStage,
    DayVoteResolutionError,
    resolve_top_group_vote,
    resolve_final_vote,
    resolve_tie_break,
    apply_survivor_replacement,
)


players = {
    "v1": DayVotePlayer("v1", True, True, "villager"),
    "v2": DayVotePlayer("v2", True, True, "villager"),
    "v3": DayVotePlayer("v3", True, True, "villager"),
    "v4": DayVotePlayer("v4", True, True, "villager"),
    "dead": DayVotePlayer("dead", False, True, "villager"),
    "left": DayVotePlayer("left", True, False, "villager"),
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




def test_top_group_includes_top_two_positions_and_boundary_ties():
    result = resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
            DayVoteSubmission("v2", "v2"),
            DayVoteSubmission("v3", "v3"),
            DayVoteSubmission("v4", "v4"),
        ],
    )

    assert result.top_group_ids == ("v2", "v3", "v4")


def test_top_group_unique_first_and_unique_second_returns_two():
    result = resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
            DayVoteSubmission("v2", "v2"),
            DayVoteSubmission("v3", "v2"),
            DayVoteSubmission("v4", "v3"),
        ],
    )

    assert result.top_group_ids == ("v2", "v3")


def test_top_group_excludes_zero_vote_players_from_boundary():
    result = resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
            DayVoteSubmission("v2", "v3"),
        ],
    )

    assert result.top_group_ids == ("v2", "v3")


def test_top_group_honors_configured_size_and_boundary_ties():
    result = resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
            DayVoteSubmission("v2", "v2"),
            DayVoteSubmission("v3", "v3"),
            DayVoteSubmission("v4", "v4"),
        ],
        top_group_size=2,
    )

    assert result.top_group_ids == ("v2", "v3", "v4")

# ---------------------------------------------------------
# 1. Unique highest vote still includes everyone at the second position
# ---------------------------------------------------------

result = resolve_top_group_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v2"),
        DayVoteSubmission("v3", "v3"),
        DayVoteSubmission("v4", "v4"),
    ],
)

check(
    "top_group_unique_highest",
    result.stage == DayVoteStage.TOP_GROUP
    and result.top_group_ids == ("v2", "v3", "v4")
    and result.vote_counts["v2"] == 2,
)


# ---------------------------------------------------------
# 2. Top Group tie -> every maximum-vote player included
# ---------------------------------------------------------

result = resolve_top_group_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v3"),
        DayVoteSubmission("v3", "v2"),
        DayVoteSubmission("v4", "v3"),
    ],
)

check(
    "top_group_tie",
    set(result.top_group_ids) == {"v2", "v3"}
    and result.vote_counts["v2"] == 2
    and result.vote_counts["v3"] == 2,
)


# ---------------------------------------------------------
# 3. Missing votes are ignored
# ---------------------------------------------------------

result = resolve_top_group_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
    ],
)

check(
    "missing_votes_ignored",
    result.top_group_ids == ("v1", "v2", "v3", "v4")
    and result.vote_counts["v2"] == 1,
)


# ---------------------------------------------------------
# 4. Dead voter rejected
# ---------------------------------------------------------

expect_error(
    "dead_voter_rejected",
    lambda: resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("dead", "v2"),
        ],
    ),
)


# ---------------------------------------------------------
# 5. Inactive voter rejected
# ---------------------------------------------------------

expect_error(
    "inactive_voter_rejected",
    lambda: resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("left", "v2"),
        ],
    ),
)


# ---------------------------------------------------------
# 6. Dead target rejected
# ---------------------------------------------------------

expect_error(
    "dead_target_rejected",
    lambda: resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "dead"),
        ],
    ),
)


# ---------------------------------------------------------
# 7. Duplicate voter rejected
# ---------------------------------------------------------

expect_error(
    "duplicate_voter_rejected",
    lambda: resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
            DayVoteSubmission("v1", "v3"),
        ],
    ),
)


# ---------------------------------------------------------
# 8. Lawyer removes protected player from candidates
# ---------------------------------------------------------

lawyer_state = DayVoteCandidateState(
    lawyer_protected_id="v2",
)

result = resolve_top_group_vote(
    players,
    [],
    lawyer_state,
)

check(
    "lawyer_removes_protected_player",
    result.legal_candidate_ids == ("v1", "v3", "v4"),
)


# ---------------------------------------------------------
# 9. Lawyer-protected player cannot receive votes
# ---------------------------------------------------------

expect_error(
    "lawyer_protected_vote_rejected",
    lambda: resolve_top_group_vote(
        players,
        [
            DayVoteSubmission("v1", "v2"),
        ],
        lawyer_state,
    ),
)


# ---------------------------------------------------------
# 10. Pollster restricts normal voting to exactly two
# ---------------------------------------------------------

pollster_state = DayVoteCandidateState(
    pollster_selected_ids=("v2", "v4"),
)

result = resolve_top_group_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v4"),
        DayVoteSubmission("v3", "v2"),
    ],
    pollster_state,
)

check(
    "pollster_two_player_restriction",
    result.legal_candidate_ids == ("v2", "v4")
    and result.top_group_ids == ("v2", "v4"),
)


# ---------------------------------------------------------
# 11. Lawyer has priority over Pollster
# ---------------------------------------------------------

combined_state = DayVoteCandidateState(
    lawyer_protected_id="v2",
    pollster_selected_ids=("v2", "v4"),
)

result = resolve_top_group_vote(
    players,
    [
        DayVoteSubmission("v1", "v4"),
        DayVoteSubmission("v2", "v4"),
        DayVoteSubmission("v3", "v4"),
    ],
    combined_state,
)

check(
    "lawyer_priority_over_pollster",
    result.legal_candidate_ids == ("v4",)
    and result.top_group_ids == ("v4",),
)


# ---------------------------------------------------------
# 12. FINAL vote unique winner
# ---------------------------------------------------------

result = resolve_final_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v3"),
        DayVoteSubmission("v3", "v2"),
    ],
    ("v2", "v3"),
)

check(
    "final_unique_winner",
    result.elimination_ids == ("v2",)
    and result.requires_tie_break is False,
)


# ---------------------------------------------------------
# 13. FINAL vote tie requires tie-break
# ---------------------------------------------------------

result = resolve_final_vote(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v3"),
    ],
    ("v2", "v3"),
)

check(
    "final_tie_requires_tie_break",
    set(result.tied_ids) == {"v2", "v3"}
    and result.elimination_ids == ()
    and result.requires_tie_break is True,
)


# ---------------------------------------------------------
# 14. Tie-break unique winner
# ---------------------------------------------------------

result = resolve_tie_break(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v3"),
        DayVoteSubmission("v3", "v2"),
    ],
    ("v2", "v3"),
)

check(
    "tie_break_unique_winner",
    result.elimination_ids == ("v2",),
)


# ---------------------------------------------------------
# 15. Persistent tie -> all remaining tied players eliminated
# ---------------------------------------------------------

result = resolve_tie_break(
    players,
    [
        DayVoteSubmission("v1", "v2"),
        DayVoteSubmission("v2", "v3"),
    ],
    ("v2", "v3"),
)

check(
    "persistent_tie_eliminates_all",
    set(result.elimination_ids) == {"v2", "v3"}
    and set(result.tied_ids) == {"v2", "v3"},
)


# ---------------------------------------------------------
# 16. Tie-break cannot target someone outside tied group
# ---------------------------------------------------------

expect_error(
    "tie_break_wrong_target_rejected",
    lambda: resolve_tie_break(
        players,
        [
            DayVoteSubmission("v1", "v4"),
        ],
        ("v2", "v3"),
    ),
)


# ---------------------------------------------------------
# 17. Tie-break with no votes -> complete, no elimination
# ---------------------------------------------------------

result = resolve_tie_break(
    players,
    [],
    ("v2", "v3"),
)

check(
    "tie_break_zero_votes_completes_without_elimination",
    result.complete is True
    and set(result.tied_ids) == set()
    and set(result.elimination_ids) == set(),
)


print("Day vote core tests completed.")

def test_survivor_replacement_allows_self_and_any_living_player():
    players = {
        "p1": DayVotePlayer("p1", True, True, "survivor"),
        "p2": DayVotePlayer("p2", True, True, "normal_villager"),
        "p3": DayVotePlayer("p3", True, True, "normal_villager"),
    }
    result = apply_survivor_replacement(
        players=players,
        top_group_ids=("p1", "p2"),
        survivor_id="p1",
        replacement_id="p1",
    )
    assert result.final_candidate_ids == ("p1", "p2")
