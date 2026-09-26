from dataclasses import dataclass
from typing import Iterable


class MafiaVoteResolutionError(Exception):
    """Raised when Group Mafia vote resolution encounters invalid state."""


@dataclass(frozen=True)
class MafiaVotePlayer:
    """
    Minimal player state required for Group Mafia vote resolution.

    The resolver intentionally remains independent from SQLAlchemy.
    """

    player_id: str
    alive: bool
    in_game: bool
    team: str


@dataclass(frozen=True)
class MafiaVoteSubmission:
    """One final Group Mafia vote submitted for the current Night."""

    voter_id: str
    target_id: str


@dataclass(frozen=True)
class MafiaVoteRoundResult:
    """
    Result of one Mafia vote round.

    A round may produce:
    - one unique winner,
    - multiple tied candidates requiring a second vote,
    - or no candidates when no valid votes were submitted.
    """

    vote_counts: dict[str, int]
    highest_vote_count: int
    tied_target_ids: tuple[str, ...]
    winner_id: str | None


@dataclass(frozen=True)
class GroupMafiaKillResult:
    """
    Final result of Group Mafia target selection.

    If winner_id is present, the Mafia group selected exactly one
    target for the group kill.

    If winner_id is None, no Group Mafia kill target was selected.
    """

    selected_target_id: str | None
    first_round: MafiaVoteRoundResult
    second_round: MafiaVoteRoundResult | None
    reason: str


GROUP_MAFIA_TEAM = "GROUP_MAFIA"


def _validate_players(
    players: dict[str, MafiaVotePlayer],
) -> None:
    """Validate the supplied player-state mapping."""

    if not isinstance(players, dict):
        raise MafiaVoteResolutionError(
            "Players must be supplied as a dictionary."
        )

    for player_id, player in players.items():
        if not player_id:
            raise MafiaVoteResolutionError(
                "Player IDs cannot be empty."
            )

        if player.player_id != player_id:
            raise MafiaVoteResolutionError(
                f"Player dictionary key '{player_id}' does not match "
                f"player ID '{player.player_id}'."
            )

        if not isinstance(player.alive, bool):
            raise MafiaVoteResolutionError(
                f"Player '{player_id}' has invalid alive state."
            )

        if not isinstance(player.in_game, bool):
            raise MafiaVoteResolutionError(
                f"Player '{player_id}' has invalid in_game state."
            )

        if not isinstance(player.team, str) or not player.team:
            raise MafiaVoteResolutionError(
                f"Player '{player_id}' has invalid team."
            )


def _eligible_voters(
    players: dict[str, MafiaVotePlayer],
) -> set[str]:
    """Return living Group Mafia players eligible to vote."""

    return {
        player.player_id
        for player in players.values()
        if (
            player.alive
            and player.in_game
            and player.team == GROUP_MAFIA_TEAM
        )
    }


def _eligible_targets(
    players: dict[str, MafiaVotePlayer],
) -> set[str]:
    """
    Return living players who may be targeted by the Group Mafia.

    Group Mafia players themselves are excluded from the target list.
    """

    return {
        player.player_id
        for player in players.values()
        if (
            player.alive
            and player.in_game
            and player.team != GROUP_MAFIA_TEAM
        )
    }


def _validate_vote_submission(
    vote: MafiaVoteSubmission,
    players: dict[str, MafiaVotePlayer],
    eligible_voters: set[str],
    eligible_targets: set[str],
) -> None:
    """Validate one final Mafia vote submission."""

    if not isinstance(vote.voter_id, str) or not vote.voter_id:
        raise MafiaVoteResolutionError(
            "Mafia vote must contain a voter ID."
        )

    if not isinstance(vote.target_id, str) or not vote.target_id:
        raise MafiaVoteResolutionError(
            "Mafia vote must contain a target ID."
        )

    if vote.voter_id not in players:
        raise MafiaVoteResolutionError(
            f"Mafia voter '{vote.voter_id}' does not exist."
        )

    if vote.target_id not in players:
        raise MafiaVoteResolutionError(
            f"Mafia vote target '{vote.target_id}' does not exist."
        )

    if vote.voter_id not in eligible_voters:
        raise MafiaVoteResolutionError(
            f"Player '{vote.voter_id}' is not an eligible Group Mafia voter."
        )

    if vote.target_id not in eligible_targets:
        raise MafiaVoteResolutionError(
            f"Player '{vote.target_id}' is not an eligible Group Mafia target."
        )


def _count_votes(
    votes: Iterable[MafiaVoteSubmission],
    players: dict[str, MafiaVotePlayer],
) -> MafiaVoteRoundResult:
    """
    Count one Mafia voting round.

    The supplied votes are expected to already represent the final
    submitted vote from each voter.
    """

    eligible_voters = _eligible_voters(players)
    eligible_targets = _eligible_targets(players)

    vote_counts: dict[str, int] = {}

    seen_voters: set[str] = set()

    for vote in votes:
        _validate_vote_submission(
            vote=vote,
            players=players,
            eligible_voters=eligible_voters,
            eligible_targets=eligible_targets,
        )

        if vote.voter_id in seen_voters:
            raise MafiaVoteResolutionError(
                f"Group Mafia voter '{vote.voter_id}' submitted "
                "more than one final vote."
            )

        seen_voters.add(vote.voter_id)

        vote_counts[vote.target_id] = (
            vote_counts.get(vote.target_id, 0) + 1
        )

    if not vote_counts:
        return MafiaVoteRoundResult(
            vote_counts={},
            highest_vote_count=0,
            tied_target_ids=(),
            winner_id=None,
        )

    highest_vote_count = max(vote_counts.values())

    tied_target_ids = tuple(
        sorted(
            target_id
            for target_id, count in vote_counts.items()
            if count == highest_vote_count
        )
    )

    winner_id = (
        tied_target_ids[0]
        if len(tied_target_ids) == 1
        else None
    )

    return MafiaVoteRoundResult(
        vote_counts=dict(sorted(vote_counts.items())),
        highest_vote_count=highest_vote_count,
        tied_target_ids=tied_target_ids,
        winner_id=winner_id,
    )


def _validate_second_round_targets(
    second_round_votes: Iterable[MafiaVoteSubmission],
    allowed_target_ids: set[str],
) -> None:
    """
    Validate that every second-round vote targets only a player
    from the first-round maximum tie.
    """

    for vote in second_round_votes:
        if vote.target_id not in allowed_target_ids:
            raise MafiaVoteResolutionError(
                f"Second-round target '{vote.target_id}' is not one "
                "of the tied first-round targets."
            )


def resolve_group_mafia_vote_round(
    players: dict[str, MafiaVotePlayer],
    votes: Iterable[MafiaVoteSubmission],
) -> MafiaVoteRoundResult:
    """Validate and count one Group Mafia voting round.

    This is intentionally separate from final kill resolution so callers that
    manage the two-stage vote lifecycle can inspect a primary-round tie
    without incorrectly treating the missing tie-break vote as an error.
    """

    _validate_players(players)
    return _count_votes(
        votes=tuple(votes),
        players=players,
    )


def resolve_group_mafia_kill(
    players: dict[str, MafiaVotePlayer],
    first_round_votes: Iterable[MafiaVoteSubmission],
    second_round_votes: Iterable[MafiaVoteSubmission] | None = None,
) -> GroupMafiaKillResult:
    """
    Resolve the Group Mafia's final kill target.

    Rules:
    - The highest vote count wins without requiring a majority.
    - A maximum tie triggers a second vote among only the tied targets.
    - A second-round tie results in no group kill.
    - Missing votes simply do not contribute.
    """

    _validate_players(players)

    first_round_votes = tuple(first_round_votes)

    first_round = resolve_group_mafia_vote_round(
        players=players,
        votes=first_round_votes,
    )

    if first_round.winner_id is not None:
        return GroupMafiaKillResult(
            selected_target_id=first_round.winner_id,
            first_round=first_round,
            second_round=None,
            reason="A unique highest-vote target was selected.",
        )

    if not first_round.tied_target_ids:
        return GroupMafiaKillResult(
            selected_target_id=None,
            first_round=first_round,
            second_round=None,
            reason="No valid Group Mafia votes were submitted.",
        )

    if second_round_votes is None:
        raise MafiaVoteResolutionError(
            "A second-round vote is required after a first-round tie."
        )

    second_round_votes = tuple(second_round_votes)

    allowed_target_ids = set(first_round.tied_target_ids)

    _validate_second_round_targets(
        second_round_votes=second_round_votes,
        allowed_target_ids=allowed_target_ids,
    )

    second_round = _count_votes(
        votes=second_round_votes,
        players=players,
    )

    if second_round.winner_id is not None:
        return GroupMafiaKillResult(
            selected_target_id=second_round.winner_id,
            first_round=first_round,
            second_round=second_round,
            reason=(
                "The first-round maximum was tied and the "
                "second-round vote selected a unique target."
            ),
        )

    return GroupMafiaKillResult(
        selected_target_id=None,
        first_round=first_round,
        second_round=second_round,
        reason=(
            "The second-round vote also tied; "
            "the Group Mafia makes no kill."
        ),
    )


class GroupMafiaVoteResolver:
    """
    Object-oriented interface for Group Mafia vote resolution.

    The resolver itself contains no database or network logic.
    """

    def resolve(
        self,
        players: dict[str, MafiaVotePlayer],
        first_round_votes: Iterable[MafiaVoteSubmission],
        second_round_votes: Iterable[MafiaVoteSubmission] | None = None,
    ) -> GroupMafiaKillResult:
        """Resolve the Group Mafia's final kill target."""

        return resolve_group_mafia_kill(
            players=players,
            first_round_votes=first_round_votes,
            second_round_votes=second_round_votes,
        )