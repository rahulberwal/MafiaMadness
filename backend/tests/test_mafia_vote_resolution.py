import pytest

from app.engine.mafia_vote_resolution import (
    MafiaVotePlayer,
    MafiaVoteResolutionError,
    MafiaVoteSubmission,
    resolve_group_mafia_kill,
    resolve_group_mafia_vote_round,
)


@pytest.fixture
def players():
    return {
        "m1": MafiaVotePlayer("m1", True, True, "GROUP_MAFIA"),
        "m2": MafiaVotePlayer("m2", True, True, "GROUP_MAFIA"),
        "dead_m": MafiaVotePlayer("dead_m", False, True, "GROUP_MAFIA"),
        "out_m": MafiaVotePlayer("out_m", True, False, "GROUP_MAFIA"),
        "v1": MafiaVotePlayer("v1", True, True, "VILLAGER"),
        "v2": MafiaVotePlayer("v2", True, True, "VILLAGER"),
        "dead_v": MafiaVotePlayer("dead_v", False, True, "VILLAGER"),
    }


@pytest.mark.parametrize(
    "submissions, second_round, reason",
    [
        ([("v1", "v2")], None, "outsider"),
        ([("m1", "m2")], None, "Mafia"),
        ([("dead_m", "v1")], None, "dead"),
        ([("out_m", "v1")], None, "inactive"),
        ([("m1", "dead_v")], None, "dead"),
        ([("m1", "v1"), ("m1", "v2")], None, "duplicate"),
        ([("m1", "v1"), ("m2", "v2")], None, "tie"),
        (
            [("m1", "v1"), ("m2", "v2")],
            [("m1", "dead_v"), ("m2", "v1")],
            "tie",
        ),
    ],
)
def test_invalid_group_mafia_vote_submissions(players, submissions, second_round, reason):
    first = [MafiaVoteSubmission(voter, target) for voter, target in submissions]
    second = (
        [MafiaVoteSubmission(voter, target) for voter, target in second_round]
        if second_round is not None
        else None
    )
    with pytest.raises(MafiaVoteResolutionError):
        resolve_group_mafia_kill(players, first, second)


def test_primary_tie_can_be_inspected_without_requesting_tie_break():
    result = resolve_group_mafia_vote_round(
        players={
            "m1": MafiaVotePlayer("m1", True, True, "GROUP_MAFIA"),
            "m2": MafiaVotePlayer("m2", True, True, "GROUP_MAFIA"),
            "v1": MafiaVotePlayer("v1", True, True, "VILLAGER"),
            "v2": MafiaVotePlayer("v2", True, True, "VILLAGER"),
        },
        votes=(
            MafiaVoteSubmission("m1", "v1"),
            MafiaVoteSubmission("m2", "v2"),
        ),
    )
    assert result.winner_id is None
    assert result.tied_target_ids == ("v1", "v2")


def test_tie_break_after_primary_tie_selects_latest_stored_tie_break_votes(players):
    result = resolve_group_mafia_kill(
        players=players,
        first_round_votes=(
            MafiaVoteSubmission("m1", "v1"),
            MafiaVoteSubmission("m2", "v2"),
        ),
        second_round_votes=(
            MafiaVoteSubmission("m1", "v2"),
            MafiaVoteSubmission("m2", "v2"),
        ),
    )
    assert result.selected_target_id == "v2"
    assert result.second_round is not None
    assert result.second_round.vote_counts == {"v2": 2}
