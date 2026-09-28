from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Iterable


class DayVoteResolutionError(Exception):
    """Raised when daytime voting cannot be resolved."""


class DayVoteStage(str, Enum):
    TOP_GROUP = "TOP_GROUP"
    FINAL = "FINAL"
    TIE_BREAK = "TIE_BREAK"


@dataclass(frozen=True)
class DayVotePlayer:
    """
    Minimal player state required by the daytime voting resolver.

    The resolver intentionally does not depend directly on SQLAlchemy
    models so that voting rules can be tested independently.
    """

    player_id: str
    alive: bool
    in_game: bool
    current_role: str | None = None


@dataclass(frozen=True)
class DayVoteSubmission:
    """One submitted daytime vote."""

    voter_id: str
    target_id: str


@dataclass(frozen=True)
class DayVoteCandidateState:
    """
    Information needed to construct the legal normal-vote candidate pool.

    lawyer_protected_id is the player selected by Lawyer during the
    previous night.

    pollster_selected_ids contains the two players selected by Pollster
    during the previous night. None means Pollster is not restricting
    this day's normal voting.
    """

    lawyer_protected_id: str | None = None
    pollster_selected_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class TopGroupResult:
    """Result of resolving the initial TOP_GROUP vote."""

    stage: DayVoteStage
    legal_candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    top_group_ids: tuple[str, ...]
    complete: bool


@dataclass(frozen=True)
class SurvivorReplacementResult:
    """Result of applying a Survivor's final-vote replacement."""

    original_candidate_ids: tuple[str, ...]
    final_candidate_ids: tuple[str, ...]
    survivor_id: str
    replacement_id: str


@dataclass(frozen=True)
class FinalVoteResult:
    """Result of resolving a FINAL vote."""

    stage: DayVoteStage
    candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    tied_ids: tuple[str, ...]
    elimination_ids: tuple[str, ...]
    requires_tie_break: bool
    complete: bool


@dataclass(frozen=True)
class TieBreakResult:
    """Result of resolving a TIE_BREAK vote."""

    stage: DayVoteStage
    candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    tied_ids: tuple[str, ...]
    elimination_ids: tuple[str, ...]
    complete: bool


def _ordered_unique(values: Iterable[str]) -> tuple[str, ...]:
    """Return values with duplicates removed while preserving order."""

    result: list[str] = []
    seen: set[str] = set()

    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)

    return tuple(result)


def _validate_players(
    players: dict[str, DayVotePlayer],
) -> None:
    """Validate the supplied player mapping."""

    if not isinstance(players, dict):
        raise DayVoteResolutionError(
            "Players must be supplied as a dictionary."
        )

    for player_id, player in players.items():
        if not player_id:
            raise DayVoteResolutionError(
                "Player IDs cannot be empty."
            )

        if player.player_id != player_id:
            raise DayVoteResolutionError(
                f"Player mapping key '{player_id}' does not match "
                f"player ID '{player.player_id}'."
            )


def _living_in_game_players(
    players: dict[str, DayVotePlayer],
) -> tuple[str, ...]:
    """Return living players who are still in the game."""

    return tuple(
        player_id
        for player_id, player in players.items()
        if player.alive and player.in_game
    )


def _validate_special_candidate_state(
    players: dict[str, DayVotePlayer],
    candidate_state: DayVoteCandidateState,
) -> None:
    """Validate Lawyer/Pollster state established before the day."""

    lawyer_id = candidate_state.lawyer_protected_id

    if lawyer_id is not None:
        if lawyer_id not in players:
            raise DayVoteResolutionError(
                f"Lawyer protected player '{lawyer_id}' does not exist."
            )

        lawyer_target = players[lawyer_id]

        if not lawyer_target.in_game:
            raise DayVoteResolutionError(
                "Lawyer cannot protect a player who is no longer "
                "in the game."
            )

        if not lawyer_target.alive:
            raise DayVoteResolutionError(
                "Lawyer cannot protect a dead player."
            )

    pollster_ids = candidate_state.pollster_selected_ids

    if pollster_ids is None:
        return

    pollster_ids = _ordered_unique(pollster_ids)

    if len(pollster_ids) != 2:
        raise DayVoteResolutionError(
            "Pollster must have exactly two selected players."
        )

    for player_id in pollster_ids:
        if player_id not in players:
            raise DayVoteResolutionError(
                f"Pollster selected unknown player '{player_id}'."
            )

        player = players[player_id]

        if not player.in_game:
            raise DayVoteResolutionError(
                f"Pollster selected player '{player_id}', who is no "
                "longer in the game."
            )

        if not player.alive:
            raise DayVoteResolutionError(
                f"Pollster selected player '{player_id}', who is dead."
            )


def get_legal_normal_candidates(
    players: dict[str, DayVotePlayer],
    candidate_state: DayVoteCandidateState | None = None,
) -> tuple[str, ...]:
    """
    Build the legal candidate pool for normal daytime voting.

    Priority:
        1. Start with living/in-game players.
        2. Remove the Lawyer-protected player.
        3. If Pollster is active, restrict candidates to Pollster's
           two selected players.
        4. Lawyer therefore has priority over Pollster.
    """

    _validate_players(players)

    if candidate_state is None:
        candidate_state = DayVoteCandidateState()

    _validate_special_candidate_state(
        players=players,
        candidate_state=candidate_state,
    )

    candidates = set(_living_in_game_players(players))

    if candidate_state.lawyer_protected_id is not None:
        candidates.discard(candidate_state.lawyer_protected_id)

    pollster_ids = candidate_state.pollster_selected_ids

    if pollster_ids is not None:
        candidates.intersection_update(pollster_ids)

    return tuple(
        player_id
        for player_id in players
        if player_id in candidates
    )


def _validate_voters(
    players: dict[str, DayVotePlayer],
    submissions: Iterable[DayVoteSubmission],
) -> tuple[DayVoteSubmission, ...]:
    """
    Validate voters and reject duplicate submissions.

    Missing votes are allowed and simply do not appear in submissions.
    """

    submissions_tuple = tuple(submissions)

    seen_pairs: set[tuple[str, str]] = set()

    for submission in submissions_tuple:
        if not submission.voter_id:
            raise DayVoteResolutionError(
                "A vote must contain a voter ID."
            )

        if not submission.target_id:
            raise DayVoteResolutionError(
                "A vote must contain a target ID."
            )

        voter = players.get(submission.voter_id)

        if voter is None:
            raise DayVoteResolutionError(
                f"Voter '{submission.voter_id}' does not exist."
            )

        if not voter.in_game:
            raise DayVoteResolutionError(
                f"Voter '{submission.voter_id}' is no longer in the game."
            )

        if not voter.alive:
            raise DayVoteResolutionError(
                f"Voter '{submission.voter_id}' is dead."
            )

        pair = (submission.voter_id, submission.target_id)
        if pair in seen_pairs:
            raise DayVoteResolutionError(
                f"Voter '{submission.voter_id}' selected target "
                f"'{submission.target_id}' more than once."
            )

        seen_pairs.add(pair)

    return submissions_tuple


def _validate_targets(
    players: dict[str, DayVotePlayer],
    submissions: Iterable[DayVoteSubmission],
    legal_candidate_ids: Iterable[str],
) -> None:
    """Validate every submitted vote target."""

    legal_candidates = set(legal_candidate_ids)

    for submission in submissions:
        target = players.get(submission.target_id)

        if target is None:
            raise DayVoteResolutionError(
                f"Target '{submission.target_id}' does not exist."
            )

        if not target.in_game:
            raise DayVoteResolutionError(
                f"Target '{submission.target_id}' is no longer "
                "in the game."
            )

        if not target.alive:
            raise DayVoteResolutionError(
                f"Target '{submission.target_id}' is dead."
            )

        if submission.target_id not in legal_candidates:
            raise DayVoteResolutionError(
                f"Target '{submission.target_id}' is not a legal "
                "candidate in this voting stage."
            )


def _count_votes(
    submissions: Iterable[DayVoteSubmission],
    candidate_ids: Iterable[str],
) -> dict[str, int]:
    """Count valid submitted votes for the supplied candidates."""

    candidate_set = set(candidate_ids)
    counts = Counter(
        submission.target_id
        for submission in submissions
        if submission.target_id in candidate_set
    )

    return {
        candidate_id: counts.get(candidate_id, 0)
        for candidate_id in candidate_ids
    }


def _maximum_vote_ids(
    vote_counts: dict[str, int],
) -> tuple[str, ...]:
    """Return all candidates tied at the highest vote count."""

    if not vote_counts:
        return ()

    maximum = max(vote_counts.values())

    return tuple(
        candidate_id
        for candidate_id, count in vote_counts.items()
        if count == maximum
    )


def resolve_top_group_vote(
    players: dict[str, DayVotePlayer],
    submissions: Iterable[DayVoteSubmission],
    candidate_state: DayVoteCandidateState | None = None,
    top_group_size: int = 2,
) -> TopGroupResult:
    """
    Resolve the initial TOP_GROUP vote.

    The normal Top Group contains the top two vote positions, including
    every legal candidate tied at the boundary of the second position.

    This means the Top Group normally contains at least two candidates
    when at least two legal candidates exist. If multiple candidates tie
    for the second-highest distinct vote count, all of them are included.

    If there are no submitted votes, the stage is still considered
    resolved with an empty Top Group.
    """

    _validate_players(players)

    if top_group_size <= 0:
        raise DayVoteResolutionError("Top Group size must be greater than zero.")

    if candidate_state is None:
        candidate_state = DayVoteCandidateState()

    legal_candidates = get_legal_normal_candidates(
        players=players,
        candidate_state=candidate_state,
    )

    submissions_tuple = _validate_voters(
        players=players,
        submissions=submissions,
    )

    _validate_targets(
        players=players,
        submissions=submissions_tuple,
        legal_candidate_ids=legal_candidates,
    )

    vote_counts = _count_votes(
        submissions=submissions_tuple,
        candidate_ids=legal_candidates,
    )

    if not submissions_tuple:
        return TopGroupResult(
            stage=DayVoteStage.TOP_GROUP,
            legal_candidate_ids=legal_candidates,
            vote_counts=vote_counts,
            top_group_ids=(),
            complete=True,
        )

    # Rank only candidates that actually received a vote. Zero-vote players
    # must never enter the Top Group merely because there are enough distinct
    # vote counts to create a zero-valued boundary. The configured Top Group
    # size is a number of vote positions, with ties at the boundary included.
    positive_candidates = tuple(
        candidate_id
        for candidate_id in legal_candidates
        if vote_counts[candidate_id] > 0
    )

    if len(positive_candidates) <= top_group_size:
        top_group_ids = positive_candidates
    else:
        ranked_counts = sorted(
            {vote_counts[candidate_id] for candidate_id in positive_candidates},
            reverse=True,
        )
        boundary_index = min(top_group_size, len(ranked_counts)) - 1
        boundary_count = ranked_counts[boundary_index]
        top_group_ids = tuple(
            candidate_id
            for candidate_id in legal_candidates
            if vote_counts[candidate_id] >= boundary_count
            and vote_counts[candidate_id] > 0
        )

    return TopGroupResult(
        stage=DayVoteStage.TOP_GROUP,
        legal_candidate_ids=legal_candidates,
        vote_counts=vote_counts,
        top_group_ids=top_group_ids,
        complete=True,
    )


def apply_survivor_replacement(
    players: dict[str, DayVotePlayer],
    top_group_ids: Iterable[str],
    survivor_id: str,
    replacement_id: str,
    candidate_state: DayVoteCandidateState | None = None,
) -> SurvivorReplacementResult:
    """
    Replace the Survivor's final-vote slot with another living player.

    The Survivor must already be in the Top Group.

    The replacement must be any living/in-game player. The Survivor may
    also select themselves; this simply leaves their Final-vote slot
    unchanged and still consumes the one-time replacement power.
    """

    _validate_players(players)

    if candidate_state is None:
        candidate_state = DayVoteCandidateState()

    original_candidates = _ordered_unique(top_group_ids)

    if survivor_id not in original_candidates:
        raise DayVoteResolutionError(
            f"Survivor '{survivor_id}' is not in the Top Group."
        )

    survivor = players.get(survivor_id)

    if survivor is None:
        raise DayVoteResolutionError(
            f"Survivor '{survivor_id}' does not exist."
        )

    if survivor.current_role != "survivor":
        raise DayVoteResolutionError(
            f"Player '{survivor_id}' is not currently the Survivor."
        )

    if not survivor.alive or not survivor.in_game:
        raise DayVoteResolutionError(
            "A dead or removed Survivor cannot use replacement."
        )

    replacement = players.get(replacement_id)

    if replacement is None:
        raise DayVoteResolutionError(
            f"Replacement player '{replacement_id}' does not exist."
        )

    if not replacement.alive or not replacement.in_game:
        raise DayVoteResolutionError(
            "Survivor replacement must be a living player "
            "still in the game."
        )

    final_candidates = tuple(
        replacement_id if candidate_id == survivor_id else candidate_id
        for candidate_id in original_candidates
    )

    return SurvivorReplacementResult(
        original_candidate_ids=original_candidates,
        final_candidate_ids=_ordered_unique(final_candidates),
        survivor_id=survivor_id,
        replacement_id=replacement_id,
    )


def resolve_final_vote(
    players: dict[str, DayVotePlayer],
    submissions: Iterable[DayVoteSubmission],
    candidate_ids: Iterable[str],
) -> FinalVoteResult:
    """
    Resolve the FINAL vote among the supplied candidates.

    A unique highest vote produces one elimination.

    A tie for the highest vote does not immediately eliminate anyone;
    it requires a TIE_BREAK vote.
    """

    _validate_players(players)

    candidates = _ordered_unique(candidate_ids)

    if not candidates:
        raise DayVoteResolutionError(
            "FINAL voting requires at least one candidate."
        )

    for candidate_id in candidates:
        player = players.get(candidate_id)

        if player is None:
            raise DayVoteResolutionError(
                f"Final candidate '{candidate_id}' does not exist."
            )

        if not player.alive or not player.in_game:
            raise DayVoteResolutionError(
                f"Final candidate '{candidate_id}' must be "
                "living and in the game."
            )

    submissions_tuple = _validate_voters(
        players=players,
        submissions=submissions,
    )

    _validate_targets(
        players=players,
        submissions=submissions_tuple,
        legal_candidate_ids=candidates,
    )

    vote_counts = _count_votes(
        submissions=submissions_tuple,
        candidate_ids=candidates,
    )

    if not submissions_tuple:
        return FinalVoteResult(
            stage=DayVoteStage.FINAL,
            candidate_ids=candidates,
            vote_counts=vote_counts,
            tied_ids=(),
            elimination_ids=(),
            requires_tie_break=False,
            complete=True,
        )

    highest_ids = _maximum_vote_ids(vote_counts)

    if len(highest_ids) == 1:
        return FinalVoteResult(
            stage=DayVoteStage.FINAL,
            candidate_ids=candidates,
            vote_counts=vote_counts,
            tied_ids=(),
            elimination_ids=highest_ids,
            requires_tie_break=False,
            complete=True,
        )

    return FinalVoteResult(
        stage=DayVoteStage.FINAL,
        candidate_ids=candidates,
        vote_counts=vote_counts,
        tied_ids=highest_ids,
        elimination_ids=(),
        requires_tie_break=True,
        complete=True,
    )


def resolve_tie_break(
    players: dict[str, DayVotePlayer],
    submissions: Iterable[DayVoteSubmission],
    tied_candidate_ids: Iterable[str],
) -> TieBreakResult:
    """
    Resolve a TIE_BREAK vote.

    Votes are legal only for the candidates tied in the previous stage.

    A unique highest vote eliminates that player.

    If the tie persists, every remaining tied candidate is eliminated.

    If no votes are submitted, the Tie-Break resolves with no elimination.
    """

    _validate_players(players)

    candidates = _ordered_unique(tied_candidate_ids)

    if not candidates:
        raise DayVoteResolutionError(
            "TIE_BREAK requires at least one tied candidate."
        )

    for candidate_id in candidates:
        player = players.get(candidate_id)

        if player is None:
            raise DayVoteResolutionError(
                f"Tie-break candidate '{candidate_id}' does not exist."
            )

        if not player.alive or not player.in_game:
            raise DayVoteResolutionError(
                f"Tie-break candidate '{candidate_id}' must be "
                "living and in the game."
            )

    submissions_tuple = _validate_voters(
        players=players,
        submissions=submissions,
    )

    _validate_targets(
        players=players,
        submissions=submissions_tuple,
        legal_candidate_ids=candidates,
    )

    vote_counts = _count_votes(
        submissions=submissions_tuple,
        candidate_ids=candidates,
    )

    if not submissions_tuple:
        return TieBreakResult(
            stage=DayVoteStage.TIE_BREAK,
            candidate_ids=candidates,
            vote_counts=vote_counts,
            tied_ids=(),
            elimination_ids=(),
            complete=True,
        )

    highest_ids = _maximum_vote_ids(vote_counts)

    if len(highest_ids) == 1:
        return TieBreakResult(
            stage=DayVoteStage.TIE_BREAK,
            candidate_ids=candidates,
            vote_counts=vote_counts,
            tied_ids=(),
            elimination_ids=highest_ids,
            complete=True,
        )

    return TieBreakResult(
        stage=DayVoteStage.TIE_BREAK,
        candidate_ids=candidates,
        vote_counts=vote_counts,
        tied_ids=highest_ids,
        elimination_ids=highest_ids,
        complete=True,
    )


class DayVoteResolver:
    """Stateless facade for daytime voting resolution."""

    def get_legal_candidates(
        self,
        players: dict[str, DayVotePlayer],
        candidate_state: DayVoteCandidateState | None = None,
    ) -> tuple[str, ...]:
        return get_legal_normal_candidates(
            players=players,
            candidate_state=candidate_state,
        )

    def resolve_top_group(
        self,
        players: dict[str, DayVotePlayer],
        submissions: Iterable[DayVoteSubmission],
        candidate_state: DayVoteCandidateState | None = None,
        top_group_size: int = 2,
    ) -> TopGroupResult:
        return resolve_top_group_vote(
            players=players,
            submissions=submissions,
            candidate_state=candidate_state,
            top_group_size=top_group_size,
        )

    def apply_survivor_replacement(
        self,
        players: dict[str, DayVotePlayer],
        top_group_ids: Iterable[str],
        survivor_id: str,
        replacement_id: str,
        candidate_state: DayVoteCandidateState | None = None,
    ) -> SurvivorReplacementResult:
        return apply_survivor_replacement(
            players=players,
            top_group_ids=top_group_ids,
            survivor_id=survivor_id,
            replacement_id=replacement_id,
            candidate_state=candidate_state,
        )

    def resolve_final(
        self,
        players: dict[str, DayVotePlayer],
        submissions: Iterable[DayVoteSubmission],
        candidate_ids: Iterable[str],
    ) -> FinalVoteResult:
        return resolve_final_vote(
            players=players,
            submissions=submissions,
            candidate_ids=candidate_ids,
        )

    def resolve_tie_break(
        self,
        players: dict[str, DayVotePlayer],
        submissions: Iterable[DayVoteSubmission],
        tied_candidate_ids: Iterable[str],
    ) -> TieBreakResult:
        return resolve_tie_break(
            players=players,
            submissions=submissions,
            tied_candidate_ids=tied_candidate_ids,
        )