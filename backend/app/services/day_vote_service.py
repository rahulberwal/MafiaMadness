from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.game import Game
from app.models.game_player import GamePlayer
from app.models.vote import GameVote, VoteStage


class DayVoteServiceError(Exception):
    """Raised when a daytime vote cannot be submitted."""


@dataclass(frozen=True)
class DayVoteResponse:
    """Application-level response for one stored daytime vote."""

    vote_id: str
    game_id: str
    round_number: int
    stage: VoteStage
    voter_id: str
    target_id: str
    submitted_at: datetime
    updated: bool


@dataclass(frozen=True)
class DayVoteBatchResponse:
    """Application-level response for one voter's complete selection."""

    vote_ids: tuple[str, ...]
    game_id: str
    round_number: int
    stage: VoteStage
    voter_id: str
    target_ids: tuple[str, ...]
    submitted_at: datetime
    updated: bool


class DayVoteService:
    """
    Service responsible for storing one player's daytime vote.

    A player has at most one stored vote per game, round, and voting stage.
    Submitting another vote in the same stage changes the existing target.

    This service does not:
    - start or close a voting stage
    - resolve Top Group, Final, or Tie-Break results
    - apply Lawyer or Pollster candidate rules
    - perform eliminations
    - commit or rollback the database transaction
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _normalize_stage(stage: VoteStage | str) -> VoteStage:
        if isinstance(stage, VoteStage):
            return stage

        try:
            return VoteStage(stage)
        except ValueError as exc:
            raise DayVoteServiceError(
                f"Invalid voting stage '{stage}'."
            ) from exc

    def _get_game(self, game_id: str) -> Game:
        game = (
            self.session.query(Game)
            .filter(Game.id == game_id)
            .first()
        )

        if game is None:
            raise DayVoteServiceError(
                f"Game '{game_id}' does not exist."
            )

        return game

    def _get_player(
        self,
        *,
        game_id: str,
        player_id: str,
        label: str,
    ) -> GamePlayer:
        player = (
            self.session.query(GamePlayer)
            .filter(
                GamePlayer.id == player_id,
                GamePlayer.game_id == game_id,
            )
            .first()
        )

        if player is None:
            raise DayVoteServiceError(
                f"{label} '{player_id}' does not belong to this game."
            )

        if not player.in_game:
            raise DayVoteServiceError(
                f"{label} '{player_id}' is no longer in the game."
            )

        if not player.alive:
            raise DayVoteServiceError(
                f"{label} '{player_id}' is dead."
            )

        return player

    def submit_vote(
        self,
        *,
        game_id: str,
        round_number: int,
        stage: VoteStage | str,
        voter_id: str,
        target_id: str,
    ) -> DayVoteResponse:
        """
        Create or replace one player's vote for a voting stage.

        The caller owns the transaction boundary. No commit or rollback
        is performed here.
        """

        if not game_id:
            raise DayVoteServiceError("Game ID is required.")

        if round_number < 0:
            raise DayVoteServiceError(
                "Round number cannot be negative."
            )

        if not voter_id:
            raise DayVoteServiceError("Voter ID is required.")

        if not target_id:
            raise DayVoteServiceError("Target ID is required.")

        vote_stage = self._normalize_stage(stage)
        self._get_game(game_id)

        self._get_player(
            game_id=game_id,
            player_id=voter_id,
            label="Voter",
        )

        self._get_player(
            game_id=game_id,
            player_id=target_id,
            label="Target",
        )

        now = self._utc_now()

        existing_vote = (
            self.session.query(GameVote)
            .filter(
                GameVote.game_id == game_id,
                GameVote.round_number == round_number,
                GameVote.stage == vote_stage,
                GameVote.voter_id == voter_id,
            )
            .first()
        )

        if existing_vote is not None:
            existing_vote.target_id = target_id
            existing_vote.submitted_at = now
            self.session.flush()

            return DayVoteResponse(
                vote_id=existing_vote.id,
                game_id=game_id,
                round_number=round_number,
                stage=vote_stage,
                voter_id=voter_id,
                target_id=target_id,
                submitted_at=existing_vote.submitted_at,
                updated=True,
            )

        vote = GameVote(
            game_id=game_id,
            round_number=round_number,
            stage=vote_stage,
            voter_id=voter_id,
            target_id=target_id,
            submitted_at=now,
        )

        self.session.add(vote)
        self.session.flush()

        return DayVoteResponse(
            vote_id=vote.id,
            game_id=game_id,
            round_number=round_number,
            stage=vote_stage,
            voter_id=voter_id,
            target_id=target_id,
            submitted_at=vote.submitted_at,
            updated=False,
        )


    def submit_votes(
        self,
        *,
        game_id: str,
        round_number: int,
        stage: VoteStage | str,
        voter_id: str,
        target_ids: list[str] | tuple[str, ...],
    ) -> DayVoteBatchResponse:
        """Replace one voter's complete checkbox selection for a stage."""
        if not game_id:
            raise DayVoteServiceError("Game ID is required.")
        if round_number < 0:
            raise DayVoteServiceError("Round number cannot be negative.")
        if not voter_id:
            raise DayVoteServiceError("Voter ID is required.")

        normalized_targets = tuple(dict.fromkeys(str(target_id) for target_id in target_ids))
        if not normalized_targets:
            raise DayVoteServiceError("At least one target is required.")

        vote_stage = self._normalize_stage(stage)
        self._get_game(game_id)
        self._get_player(game_id=game_id, player_id=voter_id, label="Voter")

        for target_id in normalized_targets:
            self._get_player(game_id=game_id, player_id=target_id, label="Target")

        now = self._utc_now()
        existing_votes = (
            self.session.query(GameVote)
            .filter(
                GameVote.game_id == game_id,
                GameVote.round_number == round_number,
                GameVote.stage == vote_stage,
                GameVote.voter_id == voter_id,
            )
            .all()
        )
        updated = bool(existing_votes)
        for vote in existing_votes:
            self.session.delete(vote)

        created: list[GameVote] = []
        for target_id in normalized_targets:
            vote = GameVote(
                game_id=game_id,
                round_number=round_number,
                stage=vote_stage,
                voter_id=voter_id,
                target_id=target_id,
                submitted_at=now,
            )
            self.session.add(vote)
            created.append(vote)

        self.session.flush()

        return DayVoteBatchResponse(
            vote_ids=tuple(vote.id for vote in created),
            game_id=game_id,
            round_number=round_number,
            stage=vote_stage,
            voter_id=voter_id,
            target_ids=normalized_targets,
            submitted_at=now,
            updated=updated,
        )
