import pytest

from app.engine.day_vote_resolution import (
    DayVoteCandidateState,
    DayVotePlayer,
    DayVoteResolutionError,
    apply_survivor_replacement,
)


@pytest.fixture
def players():
    return {
        "survivor": DayVotePlayer("survivor", True, True, "survivor"),
        "player_b": DayVotePlayer("player_b", True, True, "villager"),
        "player_c": DayVotePlayer("player_c", True, True, "villager"),
        "dead": DayVotePlayer("dead", False, True, "villager"),
        "left": DayVotePlayer("left", True, False, "villager"),
    }


def test_survivor_can_replace_self_and_take_final_vote_slot(players):
    result = apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="player_c",
    )
    assert result.survivor_id == "survivor"
    assert result.replacement_id == "player_c"
    assert result.original_candidate_ids == ("survivor", "player_b")
    assert result.final_candidate_ids == ("player_c", "player_b")


def test_survivor_replacement_allows_self(players):
    result = apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="survivor",
    )

    assert result.replacement_id == "survivor"
    assert result.final_candidate_ids == ("survivor", "player_b")


def test_survivor_replacement_allows_living_player_even_if_lawyer_protected(players):
    result = apply_survivor_replacement(
        players=players,
        top_group_ids=("survivor", "player_b"),
        survivor_id="survivor",
        replacement_id="player_c",
        candidate_state=DayVoteCandidateState(lawyer_protected_id="player_c"),
    )

    assert result.replacement_id == "player_c"
    assert result.final_candidate_ids == ("player_c", "player_b")


@pytest.mark.parametrize(
    "replacement_id, message",
    [
        ("dead", "living player"),
        ("left", "living player"),
        ("missing", "does not exist"),
    ],
)
def test_survivor_replacement_rejects_non_living_or_unknown_replacement(
    players, replacement_id, message
):
    with pytest.raises(DayVoteResolutionError, match=message):
        apply_survivor_replacement(
            players=players,
            top_group_ids=("survivor", "player_b"),
            survivor_id="survivor",
            replacement_id=replacement_id,
        )


def test_non_survivor_cannot_use_replacement(players):
    with pytest.raises(DayVoteResolutionError, match="not currently the Survivor"):
        apply_survivor_replacement(
            players=players,
            top_group_ids=("survivor", "player_b"),
            survivor_id="player_b",
            replacement_id="player_c",
        )


def test_survivor_must_be_in_top_group(players):
    with pytest.raises(DayVoteResolutionError, match="not in the Top Group"):
        apply_survivor_replacement(
            players=players,
            top_group_ids=("player_b", "player_c"),
            survivor_id="survivor",
            replacement_id="player_c",
        )


def test_dead_survivor_cannot_use_replacement(players):
    players["survivor"] = DayVotePlayer("survivor", False, True, "survivor")
    with pytest.raises(DayVoteResolutionError, match="dead or removed"):
        apply_survivor_replacement(
            players=players,
            top_group_ids=("survivor", "player_b"),
            survivor_id="survivor",
            replacement_id="player_c",
        )
