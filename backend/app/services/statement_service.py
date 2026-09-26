from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.engine.game_state import RuntimeGameState
from app.services.game_persistence import GamePersistence


class StatementServiceError(Exception):
    """Raised when a player statement cannot be submitted."""


@dataclass(frozen=True)
class StatementResponse:
    player_id: str
    round_number: int
    word_count: int
    forced_role_reveal: bool
    revealed_role: str | None
    message: str


class StatementService:
    """Record player statements and enforce pending Hypnotist reveals."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.persistence = GamePersistence(session)

    @staticmethod
    def _word_count(statement: str) -> int:
        return len(re.findall(r"\S+", statement.strip()))

    @staticmethod
    def _public_role_for_reveal(player: Any) -> str | None:
        statuses = player.statuses if isinstance(player.statuses, dict) else {}
        fake_role = statuses.get("imposter_fake_role")
        if player.current_role == "imposter" and isinstance(fake_role, str) and fake_role:
            return fake_role
        return player.current_role

    def submit_statement(
        self,
        state: RuntimeGameState,
        *,
        player_id: str,
        statement: str,
    ) -> StatementResponse:
        if state.phase_state.phase.value != "DAY":
            raise StatementServiceError("Statements can only be submitted during DAY.")

        if not isinstance(statement, str) or not statement.strip():
            raise StatementServiceError("Statement cannot be empty.")

        player = state.players.get(player_id)
        if player is None:
            raise StatementServiceError("Player does not exist.")
        if not player.in_game or not player.alive:
            raise StatementServiceError("Only living players in the game can submit statements.")
        if player.participant_type != "PLAYER":
            raise StatementServiceError("Only active players can submit statements.")

        statuses = player.statuses if isinstance(player.statuses, dict) else {}
        muted_until = statuses.get("muted_until_round")
        if isinstance(muted_until, int) and state.phase_state.round_number < muted_until:
            raise StatementServiceError("Player is muted for this day.")

        village_silenced_until = state.metadata.get("village_silenced_until_round")
        if (
            isinstance(village_silenced_until, int)
            and state.phase_state.round_number < village_silenced_until
        ):
            raise StatementServiceError("The village is silenced for this day.")

        word_count = self._word_count(statement)
        forced_role_reveal = False
        revealed_role: str | None = None

        pending = statuses.get("hypnotist_pending_reveal")
        if isinstance(pending, dict):
            forced_role_reveal = True
            revealed_role = self._public_role_for_reveal(player)
            statuses = dict(statuses)
            statuses.pop("hypnotist_pending_reveal", None)
            player.statuses = statuses

        self.persistence.append_event(
            state=state,
            event_type="STATEMENT_SUBMITTED",
            actor_id=player_id,
            data={
                "word_count": word_count,
            },
        )

        if forced_role_reveal:
            self.persistence.append_event(
                state=state,
                event_type="HYPNOTIST_ROLE_REVEALED",
                actor_id=player_id,
                data={
                    "revealed_role": revealed_role,
                    "word_count": word_count,
                    "within_first_20_words": word_count <= 20,
                    "public": True,
                },
            )

        return StatementResponse(
            player_id=player_id,
            round_number=state.phase_state.round_number,
            word_count=word_count,
            forced_role_reveal=forced_role_reveal,
            revealed_role=revealed_role,
            message=(
                f"Role reveal forced: {revealed_role}."
                if forced_role_reveal
                else "Statement recorded."
            ),
        )
