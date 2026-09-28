from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.engine.game_state import (
    RuntimeGameState,
    mark_player_left,
)
from app.services.game_persistence import GamePersistence
from app.models.game_player import GamePlayer
from app.models.vote import GameVote
from app.models.mafia_vote import MafiaVote
from app.models.action import GameAction, ActionStatus
from app.models.player_session import PlayerSession
from app.models.event_types import PLAYER_BANNED


class PlayerLifecycleServiceError(Exception):
    """Raised when a player lifecycle operation cannot be completed."""


@dataclass(frozen=True)
class PlayerLeaveResponse:
    game_id: str
    player_id: str
    display_name: str
    seat: int
    in_game: bool
    alive: bool
    left_at: datetime


class PlayerLifecycleService:
    """
    Service responsible for explicit player removal from an active game.

    Player removal is distinct from death.

    This service does not:
    - kill players
    - trigger death effects
    - resolve votes
    - assign replacement players
    - automatically remove disconnected players
    - commit or rollback transactions
    """

    def __init__(
        self,
        session: Session,
    ) -> None:
        self.session = session
        self.persistence = GamePersistence(session)

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    def leave_player(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> PlayerLeaveResponse:
        """Explicitly remove a player by their own leave request."""
        return self._remove_player(state=state, player_id=player_id, banned=False)

    def ban_player(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> PlayerLeaveResponse:
        """Ban a player at God's request without treating it as a death."""
        return self._remove_player(state=state, player_id=player_id, banned=True)

    def _remove_player(
        self,
        state: RuntimeGameState,
        player_id: str,
        banned: bool,
    ) -> PlayerLeaveResponse:
        """Apply the shared removal mechanics for leave or God ban."""

        player = state.players.get(player_id)

        if player is None:
            raise PlayerLifecycleServiceError(
                f"Unknown player: '{player_id}'."
            )

        if not player.in_game:
            raise PlayerLifecycleServiceError(
                f"Player '{player_id}' has already left the game."
            )

        persisted_player = (
            self.session.query(GamePlayer)
            .filter(
                GamePlayer.id == player_id,
                GamePlayer.game_id == state.game_id,
            )
            .first()
        )

        if persisted_player is None:
            raise PlayerLifecycleServiceError(
                f"Game player '{player_id}' does not exist."
            )

        left_at = self._utc_now()

        mark_player_left(
            state=state,
            player_id=player_id,
        )

        # A God removal is a ban, not an ordinary player leave/death. Keep the
        # historical row and seat, but make the participant permanently
        # ineligible for game participation and reconnect.
        if banned:
            player.participant_type = "BANNED"
            player.connection_state = "BANNED"
            persisted_player.participant_type = "BANNED"
            persisted_player.connection_state = "BANNED"
        persisted_player.in_game = False
        persisted_player.alive = False
        persisted_player.left_at = left_at

        # Remove the player from any in-memory voting candidates as well.
        vote_state = state.day_vote_state
        vote_state.live_votes = tuple(
            vote for vote in vote_state.live_votes
            if vote.get("voter_id") != player_id and player_id not in (vote.get("target_ids") or ())
        )
        vote_state.top_group_ids = tuple(pid for pid in vote_state.top_group_ids if pid != player_id)
        vote_state.final_candidate_ids = tuple(pid for pid in vote_state.final_candidate_ids if pid != player_id)
        vote_state.tie_break_candidate_ids = tuple(pid for pid in vote_state.tie_break_candidate_ids if pid != player_id)
        if vote_state.survivor_id == player_id:
            vote_state.survivor_id = None

        # Remove the player from all currently pending votes/actions without
        # deleting historical records. Their already-submitted choices must
        # not be able to affect a later resolution after God removes them.
        current_round = state.phase_state.round_number
        self.session.query(GameVote).filter(
            GameVote.game_id == state.game_id,
            GameVote.round_number == current_round,
            (GameVote.voter_id == player_id) | (GameVote.target_id == player_id),
        ).delete(synchronize_session=False)
        self.session.query(MafiaVote).filter(
            MafiaVote.game_id == state.game_id,
            MafiaVote.round_number == current_round,
            (MafiaVote.voter_id == player_id) | (MafiaVote.target_id == player_id),
        ).delete(synchronize_session=False)

        if banned:
            # Keep only the most recently banned player as the default
            # replacement source for the God's late-join promotion workflow.
            state.metadata["last_banned_player_id"] = player_id

            # Invalidate every reconnect token belonging to the banned player.
            # The token remains historically associated with the player, but
            # can no longer establish a connection.
            self.session.query(PlayerSession).filter(
                PlayerSession.game_player_id == player_id,
            ).update(
                {
                    PlayerSession.connected: False,
                    PlayerSession.reconnect_deadline: None,
                },
                synchronize_session=False,
            )

        pending_actions = self.session.query(GameAction).filter(
            GameAction.game_id == state.game_id,
            GameAction.actor_id == player_id,
            GameAction.status.in_((ActionStatus.SUBMITTED, ActionStatus.LOCKED)),
        ).all()
        for action in pending_actions:
            action.status = ActionStatus.INVALID
            action.result = {
                "outcome": "INVALID",
                "message": "Action cancelled because the player was removed by the God.",
            }

        if banned:
            self.persistence.record_player_banned(
                state=state,
                player_id=player_id,
            )
        else:
            self.persistence.record_player_left(
                state=state,
                player_id=player_id,
            )

        return PlayerLeaveResponse(
            game_id=state.game_id,
            player_id=player.player_id,
            display_name=player.display_name,
            seat=player.seat,
            in_game=player.in_game,
            alive=player.alive,
            left_at=left_at,
        )