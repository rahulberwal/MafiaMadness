from __future__ import annotations

from typing import Any

import socketio

from app.database import SessionLocal
from app.engine.day_vote_resolution import (
    DayVoteCandidateState,
    DayVotePlayer,
    get_legal_normal_candidates,
)
from app.models.game import Game
from app.runtime import runtime_game_registry
from app.engine.runtime_game_registry import RuntimeGameRegistryError
from app.engine.game_state import RuntimeGameState
from app.services.runtime_game_rehydration import RuntimeGameRehydrator
from app.services.god_session_service import (
    GodSessionService,
    GodSessionServiceError,
)
from app.services.player_session_service import (
    PlayerSessionService,
    PlayerSessionServiceError,
)


GAME_ROOM_PREFIX = "game:"
GOD_ROOM_PREFIX = "god:"




def _get_runtime_game_state(db, game) -> RuntimeGameState:
    """Return runtime state, rebuilding it if memory cleanup evicted it."""
    try:
        return runtime_game_registry.get(game.id)
    except RuntimeGameRegistryError:
        state = RuntimeGameRehydrator(db, runtime_game_registry).rehydrate_game(game.id)
        if state is None:
            raise RuntimeGameRegistryError(
                f"Runtime state for game '{game.id}' is unavailable."
            )
        return state

def game_room(game_id: str) -> str:
    return f"{GAME_ROOM_PREFIX}{game_id}"


def god_room(game_id: str) -> str:
    return f"{GOD_ROOM_PREFIX}{game_id}"


sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins="*",
)


def _runtime_player_payload(player: Any) -> dict[str, Any]:
    return {
        "player_id": player.player_id,
        "display_name": player.display_name,
        "seat": player.seat,
        "alive": player.alive,
        "in_game": player.in_game,
        "original_role": player.original_role,
        "current_role": player.current_role,
        "original_alignment": player.original_alignment,
        "current_alignment": player.current_alignment,
        "team": player.team,
        "statuses": player.statuses,
        "powers": player.powers,
        "role_history": player.role_history,
        "action_history": player.action_history,
        "death_info": player.death_info,
        "connection_state": player.connection_state,
        "participant_type": getattr(player, "participant_type", "PLAYER"),
    }


def _public_player_payload(player: Any) -> dict[str, Any]:
    return {
        "player_id": player.player_id,
        "display_name": player.display_name,
        "seat": player.seat,
        "alive": player.alive,
        "in_game": player.in_game,
    }


def _day_vote_state_payload(runtime_state: Any) -> dict[str, Any]:
    voting_state = runtime_state.day_vote_state
    if voting_state.active_stage == "TOP_GROUP":
        players = {
            player.player_id: DayVotePlayer(
                player_id=player.player_id,
                alive=player.alive,
                in_game=player.in_game,
                current_role=player.current_role,
            )
            for player in runtime_state.players.values()
        }
        legal_candidate_ids = list(
            get_legal_normal_candidates(
                players=players,
                candidate_state=DayVoteCandidateState(
                    lawyer_protected_id=voting_state.lawyer_protected_id,
                    pollster_selected_ids=voting_state.pollster_selected_ids,
                ),
            )
        )
    elif voting_state.active_stage == "FINAL":
        legal_candidate_ids = list(voting_state.final_candidate_ids)
    elif voting_state.active_stage == "TIE_BREAK":
        legal_candidate_ids = list(voting_state.tie_break_candidate_ids)
    else:
        legal_candidate_ids = []

    return {
        "round_number": voting_state.round_number,
        "active_stage": voting_state.active_stage,
        "legal_candidate_ids": legal_candidate_ids,
        "top_group_ids": list(voting_state.top_group_ids),
        "final_candidate_ids": list(voting_state.final_candidate_ids),
        "tie_break_candidate_ids": list(voting_state.tie_break_candidate_ids),
        "live_votes": [dict(vote) for vote in voting_state.live_votes],
    }


def _day_interruption_state_payload(runtime_state: Any) -> dict[str, Any]:
    raw_requests = runtime_state.metadata.get("day_interruption_requests", [])
    requests = []
    if isinstance(raw_requests, list):
        for item in raw_requests:
            if not isinstance(item, dict):
                continue
            try:
                requests.append({
                    "request_id": str(item["request_id"]),
                    "actor_id": str(item["actor_id"]),
                    "kind": str(item["kind"]),
                    "target_id": str(item["target_id"]),
                    "accepted_at": float(item["accepted_at"]),
                })
            except (KeyError, TypeError, ValueError):
                continue
    return {
        "pending": bool(runtime_state.metadata.get("day_interruption_pending", False)),
        "resolved": bool(runtime_state.metadata.get("day_interruption_resolved")),
        "requests": requests,
    }


def _spectator_state_payload(runtime_state: Any) -> dict[str, Any]:
    """Build the public state visible to a spectator."""
    return {
        "game_id": runtime_state.game_id,
        "room_code": runtime_state.room_code,
        "participant_type": "SPECTATOR",
        "spectators": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if getattr(candidate, "participant_type", "PLAYER") == "SPECTATOR"
        ],
        "active_players": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if getattr(candidate, "participant_type", "PLAYER") == "PLAYER"
            and candidate.in_game
            and candidate.alive
            and not bool((getattr(candidate, "metadata", {}) or {}).get("late_joiner"))
        ],
        "inactive_players": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if getattr(candidate, "participant_type", "PLAYER") != "BANNED"
            and (
                (getattr(candidate, "participant_type", "PLAYER") == "PLAYER" and candidate.in_game and not candidate.alive)
                or bool((getattr(candidate, "metadata", {}) or {}).get("late_joiner"))
            )
        ],
        "morning_announcement": runtime_state.metadata.get(
            "speaker_morning_announcement"
        ),
        "day_interruption": _day_interruption_state_payload(runtime_state),
        "night_resolved": bool(runtime_state.metadata.get("night_resolved")),
    }


def _active_player_state_payload(
    runtime_state: Any,
    player: Any,
) -> dict[str, Any]:
    """Build the private self/public roster state for a player-like participant."""
    participant_type = getattr(player, "participant_type", "PLAYER")
    return {
        "participant_type": participant_type,
        "game_id": runtime_state.game_id,
        "room_code": runtime_state.room_code,
        "status": runtime_state.phase_state.phase.value,
        "round_number": runtime_state.phase_state.round_number,
        "phase": runtime_state.phase_state.phase.value,
        "mode": runtime_state.mode,
        "ruleset_version": runtime_state.ruleset_version,
        "role_config_version": runtime_state.role_config_version,
        "mode_version": runtime_state.mode_version,
        "max_players": runtime_state.max_players,
        "player_count": sum(
            1
            for candidate in runtime_state.players.values()
            if candidate.participant_type == "PLAYER" and candidate.in_game
        ),
        # Never expose another participant's private role/power state.
        # Demigods use the same public roster boundary as ordinary players.
        "players": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if candidate.participant_type == "PLAYER"
            and candidate.in_game
            and candidate.alive
            and not bool((getattr(candidate, "metadata", {}) or {}).get("late_joiner"))
        ],
        "inactive_players": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if candidate.participant_type != "BANNED"
            and (
                (candidate.participant_type == "PLAYER" and candidate.in_game and not candidate.alive)
                or bool((getattr(candidate, "metadata", {}) or {}).get("late_joiner"))
            )
        ],
        "me": _runtime_player_payload(player),
        "day_vote": _day_vote_state_payload(runtime_state),
        "morning_announcement": runtime_state.metadata.get(
            "speaker_morning_announcement"
        ),
        "day_interruption": _day_interruption_state_payload(runtime_state),
        "night_resolved": bool(runtime_state.metadata.get("night_resolved")),
    }


def _player_state_payload(
    game: Any,
    runtime_state: Any,
    player: Any,
) -> dict[str, Any]:
    """Build the initial REST-equivalent state sent on Socket.IO connect."""
    if getattr(player, "participant_type", "PLAYER") == "SPECTATOR":
        return _spectator_state_payload(runtime_state)

    return _active_player_state_payload(runtime_state, player)


def _runtime_player_state_payload(
    runtime_state: Any,
    player: Any,
) -> dict[str, Any]:
    """Build the tailored state emitted to one connected participant."""
    if getattr(player, "participant_type", "PLAYER") == "SPECTATOR":
        return _spectator_state_payload(runtime_state)

    return _active_player_state_payload(runtime_state, player)

def _god_state_payload(runtime_state: Any) -> dict[str, Any]:
    return {
        "game_id": runtime_state.game_id,
        "room_code": runtime_state.room_code,
        "status": runtime_state.phase_state.phase.value,
        "round_number": runtime_state.phase_state.round_number,
        "phase": runtime_state.phase_state.phase.value,
        "mode": runtime_state.mode,
        "ruleset_version": runtime_state.ruleset_version,
        "role_config_version": runtime_state.role_config_version,
        "mode_version": runtime_state.mode_version,
        "max_players": runtime_state.max_players,
        "starting_core_players": runtime_state.starting_core_players,
        "god_player_id": runtime_state.god_player_id,
        "player_count": sum(
            1 for candidate in runtime_state.players.values() if candidate.in_game
        ),
        "players": [
            _runtime_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if candidate.participant_type != "BANNED"
        ],
        "inactive_players": [
            _public_player_payload(candidate)
            for candidate in runtime_state.players.values()
            if candidate.participant_type != "BANNED"
            and (
                (candidate.participant_type == "PLAYER" and candidate.in_game and not candidate.alive)
                or bool((getattr(candidate, "metadata", {}) or {}).get("late_joiner"))
            )
        ],
        "day_vote": _day_vote_state_payload(runtime_state),
        "day_interruption": _day_interruption_state_payload(runtime_state),
        "night_resolved": bool(runtime_state.metadata.get("night_resolved")),
    }


async def publish_game_state(runtime_state: Any) -> None:
    """Broadcast the current tailored state to every connected audience."""
    for player in runtime_state.players.values():
        if player.participant_type == "BANNED":
            continue
        if player.participant_type == "PLAYER" and not player.in_game:
            continue
        if player.participant_type not in {"PLAYER", "SPECTATOR", "DEMIGOD"}:
            continue
        await sio.emit(
            "game_state",
            _runtime_player_state_payload(runtime_state, player),
            room=f"player:{player.player_id}",
        )

    await sio.emit(
        "god_state",
        _god_state_payload(runtime_state),
        room=god_room(runtime_state.game_id),
    )


@sio.event
async def connect(sid: str, environ: dict, auth: dict | None):
    if not isinstance(auth, dict):
        return False

    reconnect_token = auth.get("reconnect_token")
    god_token = auth.get("god_token")

    if reconnect_token and god_token:
        return False

    db = SessionLocal()
    try:
        if reconnect_token:
            service = PlayerSessionService(db)
            try:
                player_session = service.get_session(reconnect_token)
            except PlayerSessionServiceError:
                return False

            if not player_session.connected:
                try:
                    service.reconnect(reconnect_token)
                    db.commit()
                    player_session = service.get_session(reconnect_token)
                except PlayerSessionServiceError:
                    db.rollback()
                    return False

            player = player_session.game_player
            game = player.game

            if player.participant_type == "PLAYER" and not player.in_game:
                return False

            runtime_state = _get_runtime_game_state(db, game)
            runtime_player = runtime_state.players.get(player.id)

            if runtime_player is None:
                return False

            runtime_player.connection_state = player.connection_state

            await sio.enter_room(sid, game_room(game.id))
            await sio.enter_room(sid, f"player:{player.id}")
            await sio.save_session(
                sid,
                {
                    "kind": "player",
                    "game_id": game.id,
                    "player_id": player.id,
                    "session_id": player_session.id,
                    "reconnect_token": reconnect_token,
                },
            )

            await sio.emit(
                "game_state",
                _player_state_payload(game, runtime_state, runtime_player),
                to=sid,
            )
            return True

        if god_token:
            service = GodSessionService(db)
            try:
                god_session = service.authenticate(god_token)
            except GodSessionServiceError:
                return False

            game = (
                db.query(Game)
                .filter(Game.id == god_session.game_id)
                .first()
            )
            if game is None:
                return False

            runtime_state = _get_runtime_game_state(db, game)

            await sio.enter_room(sid, game_room(game.id))
            await sio.enter_room(sid, god_room(game.id))
            await sio.save_session(
                sid,
                {
                    "kind": "god",
                    "game_id": game.id,
                    "session_id": god_session.id,
                },
            )

            await sio.emit(
                "god_connected",
                {
                    "game_id": game.id,
                    "room_code": game.room_code,
                    "status": game.status.value,
                    "round_number": runtime_state.phase_state.round_number,
                    "phase": runtime_state.phase_state.phase.value,
                },
                to=sid,
            )
            await sio.emit(
                "god_state",
                _god_state_payload(runtime_state),
                to=sid,
            )
            return True

        return False
    except Exception:
        return False
    finally:
        db.close()


@sio.event
async def disconnect(sid: str, reason: str | None = None):
    try:
        session = await sio.get_session(sid)
    except KeyError:
        return None

    if not session or session.get("kind") != "player":
        return None

    reconnect_token = session.get("reconnect_token")
    if not reconnect_token:
        return None

    db = SessionLocal()
    try:
        service = PlayerSessionService(db)
        player_session = service.get_session(reconnect_token)
        player = player_session.game_player

        if player.participant_type == "BANNED" or (player.participant_type == "PLAYER" and not player.in_game) or not player_session.connected:
            return None

        service.disconnect(reconnect_token)
        db.commit()

        runtime_state = _get_runtime_game_state(db, player.game)
        runtime_player = runtime_state.players.get(session["player_id"])
        if runtime_player is not None:
            runtime_player.connection_state = player.connection_state
            await publish_game_state(runtime_state)
    except PlayerSessionServiceError:
        db.rollback()
    except Exception:
        db.rollback()
    finally:
        db.close()

    return None


socketio_app = socketio.ASGIApp(sio)
