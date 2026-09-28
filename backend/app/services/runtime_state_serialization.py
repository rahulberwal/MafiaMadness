from __future__ import annotations

from copy import deepcopy

from app.engine.game_state import DayVoteState
from app.engine.phase_transition import GamePhase, PhaseState


def serialize_day_vote_state(
    state: DayVoteState,
) -> dict[str, object]:
    """Convert the day-vote runtime object into a JSON-safe snapshot."""
    return {
        "round_number": state.round_number,
        "active_stage": state.active_stage,
        "top_group_ids": list(state.top_group_ids),
        "final_candidate_ids": list(state.final_candidate_ids),
        "tie_break_candidate_ids": list(state.tie_break_candidate_ids),
        "lawyer_protected_id": state.lawyer_protected_id,
        "pollster_selected_ids": (
            list(state.pollster_selected_ids)
            if state.pollster_selected_ids is not None
            else None
        ),
        "survivor_id": state.survivor_id,
        "survivor_replacement_used": state.survivor_replacement_used,
        "live_votes": [dict(vote) for vote in state.live_votes],
    }


def deserialize_day_vote_state(
    data: dict | None,
) -> DayVoteState:
    """Rebuild the day-vote runtime object from a persisted snapshot."""
    if not isinstance(data, dict):
        return DayVoteState()

    return DayVoteState(
        round_number=(
            int(data["round_number"])
            if data.get("round_number") is not None
            else None
        ),
        active_stage=(
            str(data["active_stage"])
            if data.get("active_stage") is not None
            else None
        ),
        top_group_ids=tuple(data.get("top_group_ids", ()) or ()),
        final_candidate_ids=tuple(data.get("final_candidate_ids", ()) or ()),
        tie_break_candidate_ids=tuple(
            data.get("tie_break_candidate_ids", ()) or ()
        ),
        lawyer_protected_id=(
            str(data["lawyer_protected_id"])
            if data.get("lawyer_protected_id") is not None
            else None
        ),
        pollster_selected_ids=(
            tuple(data["pollster_selected_ids"])
            if data.get("pollster_selected_ids") is not None
            else None
        ),
        survivor_id=(
            str(data["survivor_id"])
            if data.get("survivor_id") is not None
            else None
        ),
        survivor_replacement_used=bool(
            data.get("survivor_replacement_used", False)
        ),
        live_votes=tuple(
            dict(vote)
            for vote in (data.get("live_votes", ()) or ())
            if isinstance(vote, dict)
        ),
    )


def serialize_paused_from(
    phase_state: PhaseState,
) -> str | None:
    """Return the persisted PAUSED source phase, if any."""
    if phase_state.phase != GamePhase.PAUSED:
        return None
    if phase_state.paused_from is None:
        return None
    return phase_state.paused_from.value


def deserialize_phase_state(
    phase: str,
    round_number: int,
    paused_from: str | None,
) -> PhaseState:
    """Rebuild the runtime phase state from persisted status fields."""
    phase_enum = GamePhase(phase)

    paused_from_enum = None
    if paused_from is not None:
        paused_from_enum = GamePhase(paused_from)

    return PhaseState(
        phase=phase_enum,
        round_number=int(round_number),
        paused_from=paused_from_enum,
    )