from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.models.vote import VoteStage
from app.services.day_vote_service import (
    DayVoteService,
    DayVoteServiceError,
)


def make_game(game_id="game-1"):
    game = MagicMock()
    game.id = game_id
    return game


def make_player(
    *,
    player_id,
    game_id="game-1",
    alive=True,
    in_game=True,
):
    player = MagicMock()
    player.id = player_id
    player.game_id = game_id
    player.alive = alive
    player.in_game = in_game
    return player


def make_query(result):
    query = MagicMock()
    filtered = MagicMock()
    filtered.first.return_value = result
    query.filter.return_value = filtered
    return query


def make_service(*, game, players, existing_vote=None):
    db = MagicMock()

    game_query = make_query(game)
    voter_query = make_query(players["voter"])
    target_query = make_query(players["target"])
    vote_query = make_query(existing_vote)

    db.query.side_effect = [
        game_query,
        voter_query,
        target_query,
        vote_query,
    ]

    return DayVoteService(db), db


def test_submit_vote_creates_new_vote():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter"),
        "target": make_player(player_id="target"),
    }

    service, db = make_service(
        game=game,
        players=players,
    )

    result = service.submit_vote(
        game_id="game-1",
        round_number=0,
        stage=VoteStage.TOP_GROUP,
        voter_id="voter",
        target_id="target",
    )

    assert result.game_id == "game-1"
    assert result.round_number == 0
    assert result.stage == VoteStage.TOP_GROUP
    assert result.voter_id == "voter"
    assert result.target_id == "target"
    created_vote = db.add.call_args.args[0]
    assert created_vote.id is None
    assert result.vote_id == created_vote.id
    assert result.updated is False

    assert created_vote.game_id == "game-1"
    assert created_vote.round_number == 0
    assert created_vote.stage == VoteStage.TOP_GROUP
    assert created_vote.voter_id == "voter"
    assert created_vote.target_id == "target"
    assert created_vote.submitted_at is not None

    db.flush.assert_called_once()


def test_submit_vote_updates_existing_vote_in_same_stage():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter"),
        "target": make_player(player_id="target"),
    }

    existing_vote = MagicMock()
    existing_vote.id = "vote-1"
    existing_vote.submitted_at = datetime.now(timezone.utc)

    service, db = make_service(
        game=game,
        players=players,
        existing_vote=existing_vote,
    )

    result = service.submit_vote(
        game_id="game-1",
        round_number=0,
        stage="TOP_GROUP",
        voter_id="voter",
        target_id="target",
    )

    assert result.vote_id == "vote-1"
    assert result.updated is True
    assert existing_vote.target_id == "target"
    assert existing_vote.submitted_at is not None

    db.add.assert_not_called()
    db.flush.assert_called_once()


def test_submit_vote_allows_same_voter_in_different_stage():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter"),
        "target": make_player(player_id="target"),
    }

    service, db = make_service(
        game=game,
        players=players,
        existing_vote=None,
    )

    result = service.submit_vote(
        game_id="game-1",
        round_number=0,
        stage=VoteStage.FINAL,
        voter_id="voter",
        target_id="target",
    )

    assert result.stage == VoteStage.FINAL
    assert result.updated is False
    db.add.assert_called_once()
    db.flush.assert_called_once()


def test_submit_vote_rejects_dead_voter():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter", alive=False),
        "target": make_player(player_id="target"),
    }

    service, db = make_service(
        game=game,
        players=players,
    )

    with pytest.raises(
        DayVoteServiceError,
        match="Voter 'voter' is dead",
    ):
        service.submit_vote(
            game_id="game-1",
            round_number=0,
            stage=VoteStage.TOP_GROUP,
            voter_id="voter",
            target_id="target",
        )

    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_submit_vote_rejects_removed_target():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter"),
        "target": make_player(player_id="target", in_game=False),
    }

    service, db = make_service(
        game=game,
        players=players,
    )

    with pytest.raises(
        DayVoteServiceError,
        match="Target 'target' is no longer in the game",
    ):
        service.submit_vote(
            game_id="game-1",
            round_number=0,
            stage=VoteStage.TOP_GROUP,
            voter_id="voter",
            target_id="target",
        )

    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_submit_vote_rejects_unknown_game():
    db = MagicMock()
    db.query.return_value = make_query(None)

    service = DayVoteService(db)

    with pytest.raises(
        DayVoteServiceError,
        match="Game 'missing-game' does not exist",
    ):
        service.submit_vote(
            game_id="missing-game",
            round_number=0,
            stage=VoteStage.TOP_GROUP,
            voter_id="voter",
            target_id="target",
        )

    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_submit_vote_rejects_invalid_stage():
    service = DayVoteService(MagicMock())

    with pytest.raises(
        DayVoteServiceError,
        match="Invalid voting stage",
    ):
        service.submit_vote(
            game_id="game-1",
            round_number=0,
            stage="INVALID",
            voter_id="voter",
            target_id="target",
        )


def test_submit_vote_rejects_negative_round():
    service = DayVoteService(MagicMock())

    with pytest.raises(
        DayVoteServiceError,
        match="Round number cannot be negative",
    ):
        service.submit_vote(
            game_id="game-1",
            round_number=-1,
            stage=VoteStage.TOP_GROUP,
            voter_id="voter",
            target_id="target",
        )


def test_submit_vote_does_not_commit_or_rollback():
    game = make_game()
    players = {
        "voter": make_player(player_id="voter"),
        "target": make_player(player_id="target"),
    }

    service, db = make_service(
        game=game,
        players=players,
    )

    service.submit_vote(
        game_id="game-1",
        round_number=0,
        stage=VoteStage.TOP_GROUP,
        voter_id="voter",
        target_id="target",
    )

    db.commit.assert_not_called()
    db.rollback.assert_not_called()
