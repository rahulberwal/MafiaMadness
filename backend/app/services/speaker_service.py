from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.engine.game_state import RuntimeGameState


class SpeakerServiceError(Exception):
    """Raised when a Speaker morning announcement cannot be generated."""


@dataclass(frozen=True)
class SpeakerAnnouncement:
    round_number: int
    total_eliminated: int
    villagers_eliminated: int | None
    mafia_eliminated: int | None
    neutral_eliminated: int | None
    speaker_id: str
    categories_visible: bool
    message: str
    dead_roles: tuple[str, ...]
    dead_role_counts: dict[str, int]


class SpeakerService:
    """Generate the public morning aggregate supplied by a living Speaker."""

    def generate_morning_announcement(
        self,
        state: RuntimeGameState,
    ) -> SpeakerAnnouncement | None:
        """Generate the Speaker's public all-time dead-role reveal at Morning.

        The reveal only occurs when the Speaker used ``dead_role_request`` during
        the preceding Night.  The role list is computed from the authoritative
        post-Night state, so deaths from earlier days/nights and the just-resolved
        Night are all included.
        """
        pending = state.metadata.get("speaker_dead_role_reveal_pending")
        if not pending:
            state.metadata.pop("speaker_morning_announcement", None)
            return None

        speaker_id = str(pending.get("speaker_id")) if isinstance(pending, dict) else str(pending)
        speaker = state.players.get(speaker_id)
        if speaker is None:
            state.metadata.pop("speaker_dead_role_reveal_pending", None)
            state.metadata.pop("speaker_morning_announcement", None)
            return None

        dead_roles = [
            player.current_role
            for player in state.players.values()
            if player.in_game and not player.alive and isinstance(player.current_role, str)
        ]
        role_counts: dict[str, int] = {}
        for role_id in dead_roles:
            role_counts[role_id] = role_counts.get(role_id, 0) + 1
        role_counts = dict(sorted(role_counts.items()))

        if dead_roles:
            labels = [
                f"{role_id.replace('_', ' ')}" + (f" x{count}" if count > 1 else "")
                for role_id, count in role_counts.items()
            ]
            message = "Dead roles revealed: " + ", ".join(labels) + "."
        else:
            message = "Dead roles revealed: none."

        announcement = SpeakerAnnouncement(
            round_number=state.phase_state.round_number,
            total_eliminated=len(dead_roles),
            villagers_eliminated=None,
            mafia_eliminated=None,
            neutral_eliminated=None,
            speaker_id=speaker_id,
            categories_visible=True,
            message=message,
            dead_roles=tuple(dead_roles),
            dead_role_counts=role_counts,
        )
        state.metadata["speaker_morning_announcement"] = {
            "round_number": announcement.round_number,
            "total_eliminated": announcement.total_eliminated,
            "villagers_eliminated": None,
            "mafia_eliminated": None,
            "neutral_eliminated": None,
            "speaker_id": announcement.speaker_id,
            "categories_visible": True,
            "message": announcement.message,
            "dead_roles": list(announcement.dead_roles),
            "dead_role_counts": dict(announcement.dead_role_counts),
        }
        state.metadata.pop("speaker_dead_role_reveal_pending", None)
        return announcement
