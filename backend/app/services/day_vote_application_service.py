from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Iterable

from sqlalchemy.orm import Session

from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import (
    DeathResolutionEffect,
    DeathResolutionPlayer,
    DeathResolutionResult,
    DeathResolver,
    create_day_vote_death_event,
)
from app.engine.day_vote_resolution import (
    DayVoteResolutionError,
    DayVoteCandidateState,
    DayVotePlayer,
    DayVoteResolver,
    DayVoteStage,
    DayVoteSubmission,
    FinalVoteResult,
    SurvivorReplacementResult,
    TieBreakResult,
    TopGroupResult,
)
from app.engine.game_state import RuntimeGameState, record_round_deaths
from app.models.event import GameEvent
from app.services.game_persistence import GamePersistence
from app.models.vote import GameVote, VoteStage


class DayVoteApplicationServiceError(Exception):
    """Raised when daytime voting cannot be started or resolved."""


@dataclass(frozen=True)
class DayVoteStartResponse:
    """Result of starting one daytime voting stage."""

    game_id: str
    round_number: int
    stage: DayVoteStage


@dataclass(frozen=True)
class DayVoteTopGroupResponse:
    """Application-level result of resolving the Top Group vote."""

    game_id: str
    round_number: int
    result: TopGroupResult


@dataclass(frozen=True)
class DayVoteFinalResponse:
    """Application-level result of resolving the Final vote."""

    game_id: str
    round_number: int
    result: FinalVoteResult


@dataclass(frozen=True)
class DayVoteSurvivorReplacementResponse:
    """Application-level result of applying Survivor replacement."""

    game_id: str
    round_number: int
    result: SurvivorReplacementResult


@dataclass(frozen=True)
class DayVoteTieBreakResponse:
    """Application-level result of resolving the Tie-Break vote."""

    game_id: str
    round_number: int
    result: TieBreakResult


@dataclass(frozen=True)
class DayVoteEliminationResponse:
    """Application-level result of processing daytime eliminations."""

    game_id: str
    round_number: int
    stage: DayVoteStage
    elimination_ids: tuple[str, ...]
    death_result: DeathResolutionResult
    elimination_events: tuple[GameEvent, ...] = ()


@dataclass(frozen=True)
class DayVoteCompletionResponse:
    """Application-level result of completing the daytime voting sequence."""

    game_id: str
    round_number: int
    stage: DayVoteStage
    elimination: DayVoteEliminationResponse


class DayVoteApplicationService:
    """Application-layer coordinator for daytime voting."""

    def __init__(
        self,
        session: Session,
        state: RuntimeGameState,
        resolver: DayVoteResolver | None = None,
        death_resolver: DeathResolver | None = None,
        top_group_size: int = 2,
    ) -> None:
        self.session = session
        self.state = state
        self.resolver = resolver or DayVoteResolver()
        self.death_resolver = death_resolver or DeathResolver()
        if top_group_size <= 0:
            raise DayVoteApplicationServiceError(
                "Top Group size must be greater than zero."
            )
        self.top_group_size = top_group_size

    def _require_day(self) -> None:
        if self.state.phase_state.phase != "DAY":
            raise DayVoteApplicationServiceError(
                "Daytime voting is only available during the day phase."
            )

        if self.state.metadata.get("day_interruption_pending"):
            raise DayVoteApplicationServiceError(
                "Daytime voting is paused while a King/Suicide Bomber interruption awaits resolution."
            )

        if self.state.metadata.get("day_interruption_resolved"):
            raise DayVoteApplicationServiceError(
                "Daytime voting was cancelled because a daytime interruption ended the day."
            )

    def _build_players(self) -> dict[str, DayVotePlayer]:
        return {
            player_id: DayVotePlayer(
                player_id=player.player_id,
                alive=player.alive,
                in_game=player.in_game,
                current_role=player.current_role,
            )
            for player_id, player in self.state.players.items()
        }

    def _build_candidate_state(self) -> DayVoteCandidateState:
        voting_state = self.state.day_vote_state
        return DayVoteCandidateState(
            lawyer_protected_id=voting_state.lawyer_protected_id,
            pollster_selected_ids=voting_state.pollster_selected_ids,
        )

    def _get_votes(self, stage: DayVoteStage) -> tuple[DayVoteSubmission, ...]:
        vote_stage = VoteStage(stage.value)

        votes = (
            self.session.query(GameVote)
            .filter(
                GameVote.game_id == self.state.game_id,
                GameVote.round_number == self.state.phase_state.round_number,
                GameVote.stage == vote_stage,
            )
            .all()
        )

        return tuple(
            DayVoteSubmission(
                voter_id=vote.voter_id,
                target_id=vote.target_id,
            )
            for vote in votes
        )

    def start_top_group(self) -> DayVoteStartResponse:
        """Start the initial Top Group voting stage."""
        self._require_day()

        voting_state = self.state.day_vote_state
        voting_state.round_number = self.state.phase_state.round_number
        voting_state.active_stage = DayVoteStage.TOP_GROUP.value
        voting_state.live_votes = ()
        voting_state.top_group_ids = ()
        voting_state.final_candidate_ids = ()
        voting_state.tie_break_candidate_ids = ()
        voting_state.survivor_id = None

        return DayVoteStartResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            stage=DayVoteStage.TOP_GROUP,
        )

    def resolve_top_group(self) -> DayVoteTopGroupResponse:
        """Resolve submitted Top Group votes for the current day."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.active_stage != DayVoteStage.TOP_GROUP.value:
            raise DayVoteApplicationServiceError(
                "Top Group voting is not the active voting stage."
            )

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        submissions = self._get_votes(DayVoteStage.TOP_GROUP)
        if not submissions:
            raise DayVoteApplicationServiceError(
                "No Top Group votes have been submitted. The voting stage remains active."
            )

        result = self.resolver.resolve_top_group(
            players=self._build_players(),
            submissions=submissions,
            candidate_state=self._build_candidate_state(),
            top_group_size=self.top_group_size,
        )

        voting_state.top_group_ids = result.top_group_ids
        voting_state.active_stage = None

        return DayVoteTopGroupResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            result=result,
        )


    def apply_survivor_replacement(
        self,
        survivor_id: str,
        replacement_id: str,
    ) -> DayVoteSurvivorReplacementResponse:
        """Apply the Survivor's one-time replacement of their Final-vote slot."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        if not voting_state.top_group_ids:
            raise DayVoteApplicationServiceError(
                "Survivor replacement requires a resolved Top Group."
            )

        if voting_state.active_stage is not None:
            raise DayVoteApplicationServiceError(
                "Survivor replacement cannot be used while a voting stage is active."
            )

        if voting_state.survivor_replacement_used:
            raise DayVoteApplicationServiceError(
                "Survivor replacement has already been used."
            )

        try:
            result = self.resolver.apply_survivor_replacement(
                players=self._build_players(),
                top_group_ids=voting_state.top_group_ids,
                survivor_id=survivor_id,
                replacement_id=replacement_id,
                candidate_state=self._build_candidate_state(),
            )
        except DayVoteResolutionError as exc:
            raise DayVoteApplicationServiceError(str(exc)) from exc

        voting_state.survivor_id = result.survivor_id
        voting_state.survivor_replacement_used = True
        voting_state.final_candidate_ids = result.final_candidate_ids

        return DayVoteSurvivorReplacementResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            result=result,
        )

    def start_final(self) -> DayVoteStartResponse:
        """Start the Final voting stage using the resolved Top Group."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        if not voting_state.top_group_ids:
            raise DayVoteApplicationServiceError(
                "Final voting requires a resolved Top Group."
            )

        if voting_state.active_stage is not None:
            raise DayVoteApplicationServiceError(
                "Another daytime voting stage is already active."
            )

        voting_state.active_stage = DayVoteStage.FINAL.value
        voting_state.live_votes = ()
        # Survivor replacement may already have changed the final candidate set.
        # Preserve that authoritative result instead of restoring the original
        # Top Group when Final voting starts.
        if not voting_state.final_candidate_ids:
            voting_state.final_candidate_ids = voting_state.top_group_ids
        voting_state.tie_break_candidate_ids = ()

        return DayVoteStartResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            stage=DayVoteStage.FINAL,
        )

    def resolve_final(self) -> DayVoteFinalResponse:
        """Resolve submitted Final votes for the current day."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.active_stage != DayVoteStage.FINAL.value:
            raise DayVoteApplicationServiceError(
                "Final voting is not the active voting stage."
            )

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        submissions = self._get_votes(DayVoteStage.FINAL)
        if not submissions:
            raise DayVoteApplicationServiceError(
                "No Final votes have been submitted. The voting stage remains active."
            )

        result = self.resolver.resolve_final(
            players=self._build_players(),
            submissions=submissions,
            candidate_ids=voting_state.final_candidate_ids,
        )

        voting_state.active_stage = (
            DayVoteStage.TIE_BREAK.value
            if result.requires_tie_break
            else None
        )
        voting_state.tie_break_candidate_ids = result.tied_ids

        return DayVoteFinalResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            result=result,
        )


    def _build_death_players(self) -> dict[str, DeathResolutionPlayer]:
        """Build the death-resolution view of the current runtime players."""
        return {
            player_id: DeathResolutionPlayer(
                player_id=player.player_id,
                alive=player.alive,
                in_game=player.in_game,
                seat=player.seat,
                current_role=player.current_role,
                original_role=player.original_role,
                current_alignment=player.current_alignment,
                team=player.team,
                statuses=(
                    deepcopy(player.statuses)
                    if isinstance(player.statuses, dict)
                    else {}
                ),
                powers=(
                    deepcopy(player.powers)
                    if isinstance(player.powers, dict)
                    else {}
                ),
                role_history=(
                    deepcopy(player.role_history)
                    if isinstance(player.role_history, list)
                    else []
                ),
                action_history=(
                    deepcopy(player.action_history)
                    if isinstance(player.action_history, list)
                    else []
                ),
                death_info=deepcopy(player.death_info),
            )
            for player_id, player in self.state.players.items()
        }

    def _apply_death_resolution(
        self,
        result: DeathResolutionResult,
    ) -> None:
        """Apply death-resolver state back to the runtime game state."""
        for player_id, resolved_player in result.updated_players.items():
            runtime_player = self.state.players.get(player_id)
            if runtime_player is None:
                raise DayVoteApplicationServiceError(
                    f"Death resolution returned unknown player '{player_id}'."
                )

            runtime_player.alive = resolved_player.alive
            runtime_player.in_game = resolved_player.in_game
            runtime_player.current_role = resolved_player.current_role
            runtime_player.original_role = resolved_player.original_role
            runtime_player.current_alignment = resolved_player.current_alignment
            runtime_player.team = resolved_player.team
            runtime_player.statuses = deepcopy(resolved_player.statuses)
            runtime_player.powers = deepcopy(resolved_player.powers)
            runtime_player.role_history = deepcopy(resolved_player.role_history)
            runtime_player.action_history = deepcopy(resolved_player.action_history)
            runtime_player.death_info = deepcopy(resolved_player.death_info)

    def resolve_eliminations(
        self,
        stage: DayVoteStage,
        elimination_ids: Iterable[str],
    ) -> DayVoteEliminationResponse:
        """Process Final/Tie-Break eliminations through the death system."""
        self._require_day()

        try:
            normalized_stage = DayVoteStage(stage)
        except ValueError as exc:
            raise DayVoteApplicationServiceError(
                "Day-vote elimination processing requires a valid voting stage."
            ) from exc

        if normalized_stage not in (DayVoteStage.FINAL, DayVoteStage.TIE_BREAK):
            raise DayVoteApplicationServiceError(
                "Day-vote eliminations can only be processed after Final or Tie-Break voting."
            )

        voting_state = self.state.day_vote_state
        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        candidate_ids = (
            voting_state.final_candidate_ids
            if normalized_stage == DayVoteStage.FINAL
            else voting_state.tie_break_candidate_ids
        )
        candidate_set = set(candidate_ids)
        normalized_elimination_ids = tuple(dict.fromkeys(elimination_ids))

        invalid_ids = tuple(
            player_id
            for player_id in normalized_elimination_ids
            if player_id not in candidate_set
        )
        if invalid_ids:
            raise DayVoteApplicationServiceError(
                "Elimination target is not a candidate in the resolved voting stage."
            )

        for player_id in normalized_elimination_ids:
            player = self.state.players.get(player_id)
            if player is None:
                raise DayVoteApplicationServiceError(
                    f"Unknown elimination target '{player_id}'."
                )
            if not player.in_game or not player.alive:
                raise DayVoteApplicationServiceError(
                    f"Player '{player_id}' is not alive and in the game."
                )

        queue = DeathQueue()
        for player_id in normalized_elimination_ids:
            queue.enqueue(
                create_day_vote_death_event(
                    victim_id=player_id,
                    metadata={
                        "game_id": self.state.game_id,
                        "round_number": self.state.phase_state.round_number,
                        "stage": normalized_stage.value,
                    },
                )
            )

        death_result = self.death_resolver.resolve(
            queue=queue,
            players=self._build_death_players(),
        )
        self._apply_death_resolution(death_result)
        # A daytime elimination can kill an actor whose accepted King/SB
        # request is still pending. Never leave that dead actor blocking DAY.
        from app.services.day_interruption_application_service import (
            DayInterruptionApplicationService,
        )
        DayInterruptionApplicationService(
            session=self.session,
            state=self.state,
        ).reconcile_requests_after_state_change()
        persistence = GamePersistence(self.session)
        elimination_events = tuple(
            persistence.record_player_eliminated(
                self.state,
                death.victim_id,
                elimination_reason="DAY_VOTE",
            )
            for death in death_result.finalized_deaths
        )
        record_round_deaths(
            self.state,
            round_number=self.state.phase_state.round_number,
            deaths=[
                {
                    "player_id": death.victim_id,
                    "alignment": (
                        death_result.updated_players[death.victim_id].current_alignment
                        or "UNKNOWN"
                    ),
                    "role": death_result.updated_players[death.victim_id].current_role,
                    "cause": death.cause.value,
                    "phase": "DAY",
                }
                for death in death_result.finalized_deaths
            ],
        )

        return DayVoteEliminationResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            stage=normalized_stage,
            elimination_ids=normalized_elimination_ids,
            death_result=death_result,
            elimination_events=elimination_events,
        )

    def complete_day_vote(
        self,
        stage: DayVoteStage,
        result: FinalVoteResult | TieBreakResult,
    ) -> DayVoteCompletionResponse:
        """Complete the resolved daytime voting sequence and clear its runtime state."""
        self._require_day()

        try:
            normalized_stage = DayVoteStage(stage)
        except ValueError as exc:
            raise DayVoteApplicationServiceError(
                "Day-vote completion requires a valid voting stage."
            ) from exc

        if normalized_stage not in (DayVoteStage.FINAL, DayVoteStage.TIE_BREAK):
            raise DayVoteApplicationServiceError(
                "Day-vote completion can only follow Final or Tie-Break voting."
            )

        voting_state = self.state.day_vote_state
        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        if voting_state.active_stage is not None:
            raise DayVoteApplicationServiceError(
                "Day-vote sequence cannot be completed while a voting stage is active."
            )

        if result.stage != normalized_stage:
            raise DayVoteApplicationServiceError(
                "Day-vote result stage does not match the completion stage."
            )

        if normalized_stage == DayVoteStage.FINAL:
            if not isinstance(result, FinalVoteResult):
                raise DayVoteApplicationServiceError(
                    "Final completion requires a Final vote result."
                )
            if result.requires_tie_break:
                raise DayVoteApplicationServiceError(
                    "Final voting is not complete because a Tie-Break is required."
                )
            expected_candidates = voting_state.final_candidate_ids
        else:
            if not isinstance(result, TieBreakResult):
                raise DayVoteApplicationServiceError(
                    "Tie-Break completion requires a Tie-Break vote result."
                )
            expected_candidates = voting_state.tie_break_candidate_ids

        if tuple(result.candidate_ids) != tuple(expected_candidates):
            raise DayVoteApplicationServiceError(
                "Day-vote result candidates do not match the active runtime voting state."
            )

        elimination = self.resolve_eliminations(
            normalized_stage,
            result.elimination_ids,
        )

        completed_round = self.state.phase_state.round_number
        voting_state.round_number = None
        voting_state.active_stage = None
        voting_state.top_group_ids = ()
        voting_state.final_candidate_ids = ()
        voting_state.tie_break_candidate_ids = ()
        voting_state.lawyer_protected_id = None
        voting_state.pollster_selected_ids = None
        voting_state.survivor_id = None

        return DayVoteCompletionResponse(
            game_id=self.state.game_id,
            round_number=completed_round,
            stage=normalized_stage,
            elimination=elimination,
        )

    def start_tie_break(self) -> DayVoteStartResponse:
        """Start the Tie-Break voting stage using the tied Final candidates."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        if not voting_state.tie_break_candidate_ids:
            raise DayVoteApplicationServiceError(
                "Tie-Break voting requires tied Final candidates."
            )

        if voting_state.active_stage != DayVoteStage.TIE_BREAK.value:
            raise DayVoteApplicationServiceError(
                "Tie-Break voting is not the active voting stage."
            )

        voting_state.live_votes = ()

        return DayVoteStartResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            stage=DayVoteStage.TIE_BREAK,
        )

    def resolve_tie_break(self) -> DayVoteTieBreakResponse:
        """Resolve submitted Tie-Break votes for the current day."""
        self._require_day()

        voting_state = self.state.day_vote_state

        if voting_state.round_number != self.state.phase_state.round_number:
            raise DayVoteApplicationServiceError(
                "Day-vote state does not belong to the current round."
            )

        if voting_state.active_stage != DayVoteStage.TIE_BREAK.value:
            raise DayVoteApplicationServiceError(
                "Tie-Break voting is not the active voting stage."
            )

        if not voting_state.tie_break_candidate_ids:
            raise DayVoteApplicationServiceError(
                "Tie-Break voting requires tied Final candidates."
            )

        submissions = self._get_votes(DayVoteStage.TIE_BREAK)

        result = self.resolver.resolve_tie_break(
            players=self._build_players(),
            submissions=submissions,
            tied_candidate_ids=voting_state.tie_break_candidate_ids,
        )

        voting_state.active_stage = None

        return DayVoteTieBreakResponse(
            game_id=self.state.game_id,
            round_number=self.state.phase_state.round_number,
            result=result,
        )
