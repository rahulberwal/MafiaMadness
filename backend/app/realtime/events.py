from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

from app.realtime.socket_server import game_room, publish_game_state, sio
from app.runtime import runtime_game_registry

_PUBLIC_DATA_FIELDS: dict[str, tuple[str, ...]] = {
    "PLAYER_JOINED": ("display_name", "seat"),
    "PLAYER_LEFT": ("display_name",),
    "PLAYER_KILLED": ("death_cause",),
    "PLAYER_ELIMINATED": ("elimination_reason",),
    "PLAYER_RESURRECTED": ("display_name",),
    "DEAD_ROLES_REVEALED": ("dead_roles", "dead_role_counts"),
    "PLAYER_TRANSFORMED": ("new_public_role",),
    "LAMB_ROLE_REVEAL": ("revealed_role",),
    "ROUND_STARTED": ("round_number", "phase"),
    "ROUND_ENDED": ("round_number",),
    "VICTORY_DECLARED": ("winner",),
    "VOTE_STARTED": ("stage",),
    "VOTE_RESOLVED": ("stage", "candidate_ids", "vote_counts", "top_group_ids", "tied_ids", "elimination_ids", "requires_tie_break", "complete"),
}

_PRIVATE_ID_EVENT_TYPES = {
    "ROUND_STARTED",
    "ROUND_ENDED",
    "ACTION_SUBMITTED",
    "ACTION_BLOCKED",
    "ACTION_REDIRECTED",
    "PROTECTION_TRIGGERED",
    "VOTE_STARTED",
    "VOTE_RESOLVED",
}


def public_event_payload(event: Any) -> dict[str, Any]:
    event_type = str(event.event_type)
    if hasattr(event.event_type, "value"):
        event_type = event.event_type.value

    data = getattr(event, "data", None) or {}

    if event_type == "PLAYER_KILLED":
        death_info = data.get("death_info") if isinstance(data, dict) else None
        public_data = {
            "death_cause": death_info.get("cause")
            if isinstance(death_info, dict) and death_info.get("cause")
            else "NIGHT_KILL"
        }
    elif event_type == "PLAYER_ELIMINATED":
        allowed = _PUBLIC_DATA_FIELDS.get(event_type, ())
        public_data = {
            key: deepcopy(data[key])
            for key in allowed
            if isinstance(data, dict) and key in data
        }
        target = getattr(event, "target", None)
        if target is not None and getattr(target, "display_name", None):
            public_data["display_name"] = target.display_name
    else:
        allowed = _PUBLIC_DATA_FIELDS.get(event_type, ())
        public_data = {
            key: deepcopy(data[key])
            for key in allowed
            if isinstance(data, dict) and key in data
        }

        if event_type == "VICTORY_DECLARED" and "winner" not in public_data:
            # Victory persistence currently stores the public outcome as
            # ``outcome``; expose only that public value as ``winner``.
            winner = data.get("outcome") if isinstance(data, dict) else None
            if winner is None:
                winner = getattr(event, "winner", None)
            if winner is not None:
                public_data["winner"] = deepcopy(winner)

    if event_type in _PRIVATE_ID_EVENT_TYPES:
        actor_id = None
        target_id = None
    else:
        actor_id = getattr(event, "actor_id", None)
        target_id = getattr(event, "target_id", None)

    return {
        "event_id": event.id,
        "game_id": event.game_id,
        "event_type": event_type,
        "round_number": event.round_number,
        "phase": event.phase,
        "actor_id": actor_id,
        "target_id": target_id,
        "data": public_data,
    }


async def _safe_emit(event_name: str, payload: Any, *, room: str) -> None:
    """Keep REST mutations from hanging on a slow/broken realtime transport."""
    try:
        await asyncio.wait_for(
            sio.emit(event_name, payload, room=room),
            timeout=2.0,
        )
    except Exception:
        # REST/database state is authoritative; realtime delivery is best effort.
        pass


def _private_event_recipient_ids(event: Any) -> tuple[str, ...]:
    """Return the participant rooms that may receive a private event."""
    event_type = getattr(event.event_type, "value", str(event.event_type))
    if event_type != "ACTION_BLOCKED":
        return ()
    actor_id = getattr(event, "actor_id", None)
    return (str(actor_id),) if actor_id else ()


def _is_private_event(event: Any) -> bool:
    event_type = getattr(event.event_type, "value", str(event.event_type))
    return event_type in {"ACTION_BLOCKED"}


async def _publish_event_to_recipients(event: Any) -> None:
    payload = public_event_payload(event)
    if _is_private_event(event):
        for player_id in _private_event_recipient_ids(event):
            await _safe_emit(
                "game_event",
                payload,
                room=f"player:{player_id}",
            )
        return

    await _safe_emit(
        "game_event",
        payload,
        room=game_room(event.game_id),
    )


async def publish_game_event(event: Any) -> None:
    await _publish_event_to_recipients(event)
    try:
        runtime_state = runtime_game_registry.get(event.game_id)
        await publish_game_state(runtime_state)
    except Exception:
        # Realtime state delivery is best-effort; persisted events remain authoritative.
        pass


async def publish_game_events(events: Any) -> None:
    events = tuple(events)
    game_ids = set()
    for event in events:
        game_ids.add(event.game_id)
        await _publish_event_to_recipients(event)

    for game_id in game_ids:
        try:
            runtime_state = runtime_game_registry.get(game_id)
            await publish_game_state(runtime_state)
        except Exception:
            # Realtime state delivery is best-effort; persisted events remain authoritative.
            pass
