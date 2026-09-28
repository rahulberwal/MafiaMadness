from dataclasses import replace
from copy import deepcopy
import logging
from datetime import datetime, timezone
from hashlib import sha256
from secrets import choice, token_urlsafe
from string import ascii_uppercase, digits

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config.loader import (
    load_game_rules,
    load_power_configuration,
    load_role_configuration,
    validate_configuration_references,
)
from app.database import get_db
from app.engine.action_resolution import ActionResolution, ResolutionEffect
from app.engine.day_vote_resolution import (
    DayVoteCandidateState,
    DayVotePlayer,
    get_legal_normal_candidates,
)
from app.engine.enums import ActionKind, ResolutionOutcome, DeathCause
from app.engine.mafia_vote_resolution import (
    MafiaVotePlayer,
    MafiaVoteSubmission,
    GroupMafiaKillResult,
    MafiaVoteResolutionError,
    resolve_group_mafia_kill,
    resolve_group_mafia_vote_round,
)
from app.engine.private_information import known_group_mafia_ids_for_assassin
from app.engine.player_history import (
    append_action_history,
    build_action_history_entry,
)
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.types import ActionIntent, ResolutionResult
from app.engine.role_initialization import initialize_role_state
from app.engine.role_assignment import (
    AssignedRole,
    RoleAssignmentError,
    assign_roles_manually,
)
from app.engine.phase_transition import (
    GamePhase,
    PhaseState,
)
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.models.action import ActionStatus, GameAction
from app.models.event import GameEvent
from app.models.event_types import ACTION_SUBMITTED, PLAYER_LEFT
from app.models.player_session import PlayerSession
from app.models.vote import GameVote, VoteStage
from app.models.mafia_vote import MafiaVote, MafiaVoteStage
from app.engine.runtime_game_registry import RuntimeGameRegistryError
from app.runtime import runtime_game_registry
from app.services.runtime_game_rehydration import RuntimeGameRehydrator
from app.services.game_application_service import (
    GameApplicationService,
    GameApplicationServiceError,
)
from app.services.god_authorization_service import (
    GodAuthorizationService,
    GodAuthorizationServiceError,
)
from app.services.god_session_service import GodSessionService
from app.realtime.events import (
    publish_game_event,
    publish_game_events,
)
from app.realtime.socket_server import publish_game_state
from app.services.player_session_service import (
    PlayerSessionService,
    PlayerSessionServiceError,
)
from app.services.player_lifecycle_service import (
    PlayerLifecycleService,
    PlayerLifecycleServiceError,
)
from app.services.day_vote_service import (
    DayVoteService,
    DayVoteServiceError,
)
from app.services.game_service import GameService, GameServiceError, _resolution_result_to_dict, _effects_to_dict
from app.services.runtime_state_transaction import (
    snapshot_runtime_state,
    restore_runtime_state,
)
from app.services.day_interruption_application_service import (
    DayInterruptionApplicationService,
    DayInterruptionApplicationServiceError,
)
from app.services.day_vote_application_service import (
    DayVoteApplicationService,
    DayVoteApplicationServiceError,
)
from app.services.game_persistence import GamePersistence
from app.services.night_resolution_service import (
    NightResolutionService,
    NightResolutionServiceError,
)
from app.services.statement_service import (
    StatementService,
    StatementServiceError,
)


logger = logging.getLogger(__name__)


def _get_runtime_game_state(
    db: Session,
    game: Game,
) -> RuntimeGameState:
    """Return live runtime state, rehydrating it after memory eviction/restart."""
    try:
        return runtime_game_registry.get(game.id)
    except RuntimeGameRegistryError:
        state = RuntimeGameRehydrator(db, runtime_game_registry).rehydrate_game(
            game.id
        )
        if state is None:
            raise RuntimeGameRegistryError(
                f"Runtime state for game '{game.id}' is unavailable."
            )
        return state


def _log_api_exception(operation: str, exc: Exception, **context: object) -> None:
    """Log server-side diagnostics while API responses remain generic."""
    diagnostic_context = {
        "operation": operation,
        "exception_type": type(exc).__name__,
        **{key: value for key, value in context.items() if value is not None},
    }
    logger.exception(
        "%s failed",
        operation,
        extra={"diagnostic_context": diagnostic_context},
    )


router = APIRouter(
    prefix="/games",
    tags=["games"],
)


ROOM_CODE_ALPHABET = ascii_uppercase + digits
ROOM_CODE_LENGTH = 6
SUPPORTED_MODES = {"normal", "extended", "turbo"}
NIGHT_RESOLVED_EVENT = "NIGHT_RESOLVED"


class CreateGameRequest(BaseModel):
    mode: str = Field(min_length=1)


class CreateGameResponse(BaseModel):
    id: str
    room_code: str
    status: str
    mode: str
    ruleset_version: str
    role_config_version: str
    mode_version: str
    max_players: int
    god_token: str


class GameResponse(BaseModel):
    id: str
    room_code: str
    status: str
    round_number: int
    mode: str
    ruleset_version: str
    role_config_version: str
    mode_version: str
    max_players: int
    player_count: int


class PublicPlayerStateResponse(BaseModel):
    player_id: str
    display_name: str
    seat: int
    alive: bool
    in_game: bool


class PrivatePlayerStateResponse(BaseModel):
    participant_type: str = "PLAYER"
    player_id: str
    display_name: str
    seat: int
    alive: bool
    in_game: bool
    original_role: str | None
    current_role: str | None
    original_alignment: str | None
    current_alignment: str | None
    team: str | None
    statuses: list | dict | None
    powers: dict | None
    role_history: list | None
    action_history: list | None
    death_info: dict | None
    connection_state: str
    known_group_mafia_ids: tuple[str, ...] = ()


class DayVoteStateResponse(BaseModel):
    round_number: int | None = None
    active_stage: str | None = None
    legal_candidate_ids: tuple[str, ...] = ()
    top_group_ids: tuple[str, ...] = ()
    final_candidate_ids: tuple[str, ...] = ()
    tie_break_candidate_ids: tuple[str, ...] = ()
    survivor_replacement_used: bool = False
    live_votes: tuple[DayVoteLiveVoteResponse, ...] = ()


class SurvivorReplacementRequest(BaseModel):
    reconnect_token: str
    replacement_id: str


class SurvivorReplacementResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    survivor_id: str
    replacement_id: str
    original_candidate_ids: tuple[str, ...]
    final_candidate_ids: tuple[str, ...]


class DayInterruptionRequestResponse(BaseModel):
    request_id: str
    actor_id: str
    kind: str
    target_id: str
    accepted_at: float


class DayInterruptionStateResponse(BaseModel):
    pending: bool = False
    resolved: bool = False
    requests: tuple[DayInterruptionRequestResponse, ...] = ()


class SpectatorStateResponse(BaseModel):
    game_id: str
    room_code: str
    participant_type: str
    spectators: tuple[PublicPlayerStateResponse, ...]
    active_players: tuple[PublicPlayerStateResponse, ...]
    inactive_players: tuple[PublicPlayerStateResponse, ...] = ()
    morning_announcement: dict | None = None
    day_interruption: DayInterruptionStateResponse = Field(default_factory=DayInterruptionStateResponse)
    night_resolved: bool = False
    day_result_pending: bool = False


class GameHistoryVoteResponse(BaseModel):
    stage: VoteStage
    voter_id: str
    voter_name: str
    target_id: str
    target_name: str


class GameHistoryMessageResponse(BaseModel):
    message: str
    actor_id: str | None = None
    target_id: str | None = None


class GameHistoryEventResponse(BaseModel):
    event_type: str
    phase: str
    target_id: str
    target_name: str
    reason: str | None = None


class GameHistoryRoundResponse(BaseModel):
    round_number: int
    votes: tuple[GameHistoryVoteResponse, ...]
    players_eliminated: int
    villagers_eliminated: int | None
    mafia_eliminated: int | None
    neutral_eliminated: int | None
    messages: tuple[GameHistoryMessageResponse, ...] = ()
    events: tuple[GameHistoryEventResponse, ...] = ()


class GameHistoryResponse(BaseModel):
    rounds: tuple[GameHistoryRoundResponse, ...]


class PlayerGameStateResponse(BaseModel):
    participant_type: str
    game_id: str
    room_code: str
    status: str
    round_number: int
    phase: str
    mode: str
    ruleset_version: str
    role_config_version: str
    mode_version: str
    max_players: int
    player_count: int
    players: tuple[PublicPlayerStateResponse, ...]
    me: PrivatePlayerStateResponse
    inactive_players: tuple[PublicPlayerStateResponse, ...] = ()
    day_vote: DayVoteStateResponse = Field(default_factory=DayVoteStateResponse)
    morning_announcement: dict | None = None
    day_interruption: DayInterruptionStateResponse = Field(default_factory=DayInterruptionStateResponse)
    night_resolved: bool = False
    day_result_pending: bool = False


class GodGameStateResponse(BaseModel):
    game_id: str
    room_code: str
    status: str
    round_number: int
    phase: str
    mode: str
    ruleset_version: str
    role_config_version: str
    mode_version: str
    max_players: int
    starting_core_players: int | None
    god_player_id: str | None
    player_count: int
    players: tuple[PrivatePlayerStateResponse, ...]
    replacement_available: bool = False
    day_vote: DayVoteStateResponse = Field(default_factory=DayVoteStateResponse)
    morning_announcement: dict | None = None
    day_interruption: DayInterruptionStateResponse = Field(default_factory=DayInterruptionStateResponse)
    night_resolved: bool = False
    day_result_pending: bool = False
    night_resolution_log: tuple[dict, ...] = ()


class JoinGameRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=64)


class JoinGameResponse(BaseModel):
    participant_type: str
    game_id: str
    room_code: str
    player_id: str
    session_id: str
    display_name: str
    seat: int
    status: str
    reconnect_token: str


class SessionTokenRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)


class PlayerActionRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    action_kind: ActionKind
    power_id: str | None = None
    target_ids: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


class PlayerActionResponse(BaseModel):
    action_id: str | None
    game_id: str
    room_code: str
    round_number: int
    phase: str
    outcome: str
    actor_id: str
    action_kind: ActionKind
    power_id: str | None
    target_ids: tuple[str, ...]
    successful_targets: tuple[str, ...]
    blocked_targets: tuple[str, ...]
    message: str | None


class StatementRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    statement: str = Field(min_length=1, max_length=4000)


class StatementResponseModel(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    player_id: str
    word_count: int
    forced_role_reveal: bool
    revealed_role: str | None
    message: str


class DayVoteRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    stage: VoteStage
    target_ids: list[str] = Field(default_factory=list)
    # Kept temporarily for backward compatibility with older clients/tests.
    target_id: str | None = None


class DayVoteLiveVoteResponse(BaseModel):
    voter_id: str
    target_ids: tuple[str, ...] = ()


class DayVoteResponseModel(BaseModel):
    vote_id: str | None
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    voter_id: str
    target_id: str | None = None
    target_ids: tuple[str, ...] = ()
    submitted_at: str
    updated: bool


class MafiaVoteRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    stage: MafiaVoteStage = MafiaVoteStage.PRIMARY
    target_id: str = Field(min_length=1)


class MafiaVoteStateResponse(BaseModel):
    round_number: int
    stage: MafiaVoteStage
    group_members: tuple[PublicPlayerStateResponse, ...]
    target_players: tuple[PublicPlayerStateResponse, ...]
    own_vote_target_id: str | None = None
    vote_counts: dict[str, int] = Field(default_factory=dict)
    tied_target_ids: tuple[str, ...] = ()


class GodMafiaVoteResolutionResponse(BaseModel):
    round_number: int
    stage: MafiaVoteStage
    selected_target_id: str | None
    tied_target_ids: tuple[str, ...]
    requires_tie_break: bool
    reason: str

class GrannySacrificeVoteRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    stage: str = "PRIMARY"
    target_id: str = Field(min_length=1)


class GrannySacrificeVoteStateResponse(BaseModel):
    round_number: int
    stage: str
    group_members: tuple[PublicPlayerStateResponse, ...]
    target_players: tuple[PublicPlayerStateResponse, ...]
    own_vote_target_id: str | None = None
    vote_counts: dict[str, int] = Field(default_factory=dict)
    tied_target_ids: tuple[str, ...] = ()
    pending: bool
    resolved: bool
    selected_target_id: str | None = None


class GodGrannySacrificeResolutionResponse(BaseModel):
    round_number: int
    stage: str
    selected_target_id: str | None
    tied_target_ids: tuple[str, ...]
    requires_tie_break: bool
    reason: str


class GodDayVoteStartResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage


class GodDayVoteTopGroupResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    legal_candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    top_group_ids: tuple[str, ...]
    complete: bool


class GodDayVoteFinalResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    tied_ids: tuple[str, ...]
    elimination_ids: tuple[str, ...]
    requires_tie_break: bool
    complete: bool


class GodDayVoteTieBreakResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    candidate_ids: tuple[str, ...]
    vote_counts: dict[str, int]
    tied_ids: tuple[str, ...]
    elimination_ids: tuple[str, ...]
    complete: bool


class GodDayVoteCompletionRequest(BaseModel):
    god_token: str = Field(min_length=1)
    stage: VoteStage


class GodDayVoteCompletionResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    elimination_ids: tuple[str, ...]
    status: str
    phase: str


class GodTokenRequest(BaseModel):
    god_token: str = Field(min_length=1)


class GodDayInterruptionDecisionRequest(BaseModel):
    god_token: str = Field(min_length=1)
    winning_request_id: str = Field(min_length=1)


class GodDayInterruptionResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    outcome: str
    winning_request_id: str | None
    winning_actor_id: str | None
    winning_target_id: str | None
    phase: str
    requires_god_decision: bool


class GodTransitionResponse(BaseModel):
    game_id: str
    room_code: str
    status: str
    phase: str
    round_number: int


class GodRoleAssignment(BaseModel):
    player_id: str = Field(min_length=1)
    role_id: str = Field(min_length=1)


class GodSetupRolesRequest(BaseModel):
    god_token: str = Field(min_length=1)
    assignments: list[GodRoleAssignment] = Field(min_length=1)


class GodParticipantUpdateRequest(BaseModel):
    god_token: str = Field(min_length=1)
    player_id: str = Field(min_length=1)
    participant_type: str = Field(pattern="^(SPECTATOR|DEMIGOD)$")


class GodParticipantUpdateResponse(BaseModel):
    game_id: str
    room_code: str
    player_id: str
    participant_type: str


class GodRemovePlayerRequest(BaseModel):
    god_token: str = Field(min_length=1)
    player_id: str = Field(min_length=1)


class GodLateRoleAssignmentRequest(BaseModel):
    god_token: str = Field(min_length=1)
    player_id: str = Field(min_length=1)
    role_id: str = Field(min_length=1)
    use_last_removed_history: bool = False


class GodRoundZeroRoleUpdateResponse(BaseModel):
    game_id: str
    room_code: str
    status: str
    phase: str
    round_number: int
    starting_core_players: int
    assignment_count: int


class GodLateRoleAssignmentResponse(BaseModel):
    game_id: str
    room_code: str
    player_id: str
    role_id: str
    participant_type: str
    phase: str


class GodSetupRolesResponse(BaseModel):
    game_id: str
    room_code: str
    status: str
    phase: str
    round_number: int
    starting_core_players: int
    assignment_count: int


class GodNightResolutionResponse(BaseModel):
    game_id: str
    room_code: str
    round_number: int
    phase: str
    status: str
    processed_action_count: int
    finalized_death_ids: tuple[str, ...]
    resolution_log: tuple[dict, ...] = ()


class GodVictoryCheckResponse(BaseModel):
    game_id: str
    room_code: str
    status: str
    phase: str
    round_number: int
    outcome: str
    living_mafia: int
    living_villagers: int
    living_core_players: int
    check_activated: bool
    activation_threshold: int
    mafia_ratio_met: bool
    all_mafia_eliminated: bool


class DisconnectGameResponse(BaseModel):
    game_id: str
    room_code: str
    player_id: str
    session_id: str
    display_name: str
    seat: int
    connected: bool
    game_status: str


class ReconnectGameResponse(BaseModel):
    game_id: str
    room_code: str
    player_id: str
    session_id: str
    display_name: str
    seat: int
    status: str


class LeaveGameResponse(BaseModel):
    game_id: str
    room_code: str
    player_id: str
    display_name: str
    seat: int
    in_game: bool
    alive: bool
    left_at: str


def _generate_room_code() -> str:
    return "".join(
        choice(ROOM_CODE_ALPHABET)
        for _ in range(ROOM_CODE_LENGTH)
    )


def _create_unique_room_code(db: Session) -> str:
    for _ in range(10):
        room_code = _generate_room_code()
        existing = (
            db.query(Game.id)
            .filter(Game.room_code == room_code)
            .first()
        )

        if existing is None:
            return room_code

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Unable to generate a unique room code.",
    )


def _get_mode_configuration(role_configuration, mode: str):
    if mode == "normal":
        return role_configuration.modes.normal

    if mode == "extended":
        return role_configuration.modes.extended

    if mode == "turbo":
        return role_configuration.modes.turbo

    return None


def _create_reconnect_token() -> tuple[str, str]:
    reconnect_token = token_urlsafe(32)
    reconnect_token_hash = sha256(
        reconnect_token.encode("utf-8")
    ).hexdigest()

    return reconnect_token, reconnect_token_hash


def _get_next_available_seat(game: Game) -> int | None:
    # Seats are persistent historical identifiers and therefore remain occupied
    # even after a player is banned/removed or dies. Never reuse one in a new
    # GamePlayer row. The active-player count, not the numeric seat range,
    # enforces max_players, so a replacement seat may safely continue above
    # max_players when every original seat has historical ownership.
    occupied_seats = {player.seat for player in game.players}

    seat = 1
    while seat in occupied_seats:
        seat += 1
    return seat


def _get_next_spectator_seat(game: Game) -> int:
    """Allocate a unique historical seat for a spectator/late joiner."""
    occupied_seats = {player.seat for player in game.players}
    seat = game.max_players + 1
    while seat in occupied_seats:
        seat += 1
    return seat


def _create_runtime_game_state(
    game: Game,
) -> RuntimeGameState:
    return RuntimeGameState(
        game_id=game.id,
        room_code=game.room_code,
        phase_state=PhaseState(
            phase=GamePhase.LOBBY,
            round_number=0,
        ),
        mode=game.mode,
        ruleset_version=game.ruleset_version,
        role_config_version=game.role_config_version,
        mode_version=game.mode_version,
        max_players=game.max_players,
    )


def _create_runtime_player_state(
    player: GamePlayer,
) -> RuntimePlayerState:
    return RuntimePlayerState(
        player_id=player.id,
        display_name=player.display_name,
        seat=player.seat,
        alive=player.alive,
        in_game=player.in_game,
        original_role=player.original_role,
        current_role=player.current_role,
        original_alignment=player.original_alignment,
        current_alignment=player.current_alignment,
        team=player.team,
        statuses=player.statuses,
        powers=player.powers,
        role_history=player.role_history,
        action_history=player.action_history,
        death_info=player.death_info,
        connection_state=player.connection_state,
        participant_type=getattr(player, "participant_type", "PLAYER"),
        metadata=dict(player.player_metadata or {}),
    )


def _public_player_state(
    player: RuntimePlayerState,
) -> PublicPlayerStateResponse:
    return PublicPlayerStateResponse(
        player_id=player.player_id,
        display_name=player.display_name,
        seat=player.seat,
        alive=player.alive,
        in_game=player.in_game,
    )


def _inactive_public_players(runtime_state: RuntimeGameState) -> tuple[PublicPlayerStateResponse, ...]:
    """Return dead players and late joiners for the secondary roster section."""
    return tuple(
        _public_player_state(player)
        for player in runtime_state.players.values()
        if player.participant_type != "BANNED"
        and (
            (player.participant_type == "PLAYER" and not player.alive and player.in_game)
            or bool((player.metadata or {}).get("late_joiner"))
        )
    )


def _known_group_mafia_ids_for_player(
    player: RuntimePlayerState,
    runtime_state: RuntimeGameState,
) -> tuple[str, ...]:
    """Return Group Mafia identities for the Assassin's private state."""
    return known_group_mafia_ids_for_assassin(
        player_id=player.player_id,
        current_role=player.current_role,
        players=runtime_state.players.values(),
    )

def _private_player_state(
    player: RuntimePlayerState,
    *,
    known_group_mafia_ids: tuple[str, ...] = (),
) -> PrivatePlayerStateResponse:
    return PrivatePlayerStateResponse(
        participant_type=player.participant_type,
        player_id=player.player_id,
        display_name=player.display_name,
        seat=player.seat,
        alive=player.alive,
        in_game=player.in_game,
        original_role=player.original_role,
        current_role=player.current_role,
        original_alignment=player.original_alignment,
        current_alignment=player.current_alignment,
        team=player.team,
        statuses=player.statuses,
        powers=player.powers,
        role_history=player.role_history,
        action_history=player.action_history,
        death_info=player.death_info,
        connection_state=player.connection_state,
        known_group_mafia_ids=known_group_mafia_ids,
    )


def _event_ids_for_game(db: Session, game_id: str) -> set[str]:
    return {
        event_id
        for (event_id,) in db.query(GameEvent.id)
        .filter(GameEvent.game_id == game_id)
        .all()
    }


def _new_events_for_game(
    db: Session,
    game_id: str,
    previous_event_ids: set[str],
) -> list[GameEvent]:
    return (
        db.query(GameEvent)
        .filter(
            GameEvent.game_id == game_id,
            ~GameEvent.id.in_(previous_event_ids) if previous_event_ids else True,
        )
        .order_by(GameEvent.created_at.asc())
        .all()
    )


@router.post(
    "",
    response_model=CreateGameResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_game(
    request: CreateGameRequest,
    db: Session = Depends(get_db),
) -> CreateGameResponse:
    mode = request.mode.strip().lower()

    if mode not in SUPPORTED_MODES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unsupported mode '{request.mode}'. "
                "Supported modes are: normal, extended, turbo."
            ),
        )

    try:
        rules = load_game_rules()
        role_configuration = load_role_configuration()
        power_configuration = load_power_configuration()

        validate_configuration_references(
            role_configuration,
            power_configuration,
        )
    except Exception as exc:
        _log_api_exception("create_game", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Game configuration is invalid or unavailable.",
        ) from exc

    mode_configuration = _get_mode_configuration(
        role_configuration,
        mode,
    )

    if mode_configuration is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Mode configuration '{mode}' is unavailable.",
        )

    room_code = _create_unique_room_code(db)

    game = Game(
        room_code=room_code,
        status=GameStatus.LOBBY,
        round_number=0,
        mode=mode,
        ruleset_version=rules.ruleset_version,
        role_config_version=role_configuration.role_config_version,
        mode_version=role_configuration.role_config_version,
        max_players=rules.player_limits.hard_max_players,
    )

    db.add(game)

    try:
        db.flush()

        god_session_service = GodSessionService(db)
        god_session = god_session_service.create_session(
            game.id,
        )

        db.commit()
        db.refresh(game)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to create game with the generated room code.",
        ) from exc

    runtime_state = _create_runtime_game_state(game)

    try:
        runtime_game_registry.register(runtime_state)
    except Exception as exc:
        _log_api_exception("create_game", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to initialize runtime game state.",
        ) from exc

    return CreateGameResponse(
        id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        mode=game.mode,
        ruleset_version=game.ruleset_version,
        role_config_version=game.role_config_version,
        mode_version=game.mode_version,
        max_players=game.max_players,
        god_token=god_session.god_token,
    )


@router.get(
    "/{room_code}",
    response_model=GameResponse,
)
def get_game(
    room_code: str,
    db: Session = Depends(get_db),
) -> GameResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    player_count = sum(
        1
        for player in game.players
        if player.in_game
    )

    return GameResponse(
        id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        round_number=game.round_number,
        mode=game.mode,
        ruleset_version=game.ruleset_version,
        role_config_version=game.role_config_version,
        mode_version=game.mode_version,
        max_players=game.max_players,
        player_count=player_count,
    )


def _legal_day_vote_candidate_ids(runtime_state: RuntimeGameState) -> tuple[str, ...]:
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
        return get_legal_normal_candidates(
            players=players,
            candidate_state=DayVoteCandidateState(
                lawyer_protected_id=voting_state.lawyer_protected_id,
                pollster_selected_ids=voting_state.pollster_selected_ids,
            ),
        )
    if voting_state.active_stage == "FINAL":
        return tuple(voting_state.final_candidate_ids)
    if voting_state.active_stage == "TIE_BREAK":
        return tuple(voting_state.tie_break_candidate_ids)
    return ()


def _day_vote_stage_display(stage: VoteStage) -> str:
    return {
        VoteStage.TOP_GROUP: "Top Group",
        VoteStage.FINAL: "Final",
        VoteStage.TIE_BREAK: "Tie-Break",
    }.get(stage, str(stage))


def _day_vote_state_response(runtime_state: RuntimeGameState) -> DayVoteStateResponse:
    voting_state = runtime_state.day_vote_state

    return DayVoteStateResponse(
        round_number=voting_state.round_number,
        active_stage=voting_state.active_stage,
        legal_candidate_ids=_legal_day_vote_candidate_ids(runtime_state),
        top_group_ids=tuple(voting_state.top_group_ids),
        final_candidate_ids=tuple(voting_state.final_candidate_ids),
        tie_break_candidate_ids=tuple(voting_state.tie_break_candidate_ids),
        survivor_replacement_used=bool(voting_state.survivor_replacement_used),
        live_votes=tuple(
            DayVoteLiveVoteResponse(
                voter_id=str(vote.get("voter_id")),
                target_ids=tuple(
                    str(target_id)
                    for target_id in (vote.get("target_ids") or ())
                ),
            )
            for vote in voting_state.live_votes
            if vote.get("voter_id")
        ),
    )


def _create_day_vote_service(db: Session, runtime_state: RuntimeGameState) -> DayVoteApplicationService:
    rules = load_game_rules()
    return DayVoteApplicationService(
        session=db,
        state=runtime_state,
        top_group_size=rules.day_voting.normal_top_group_size,
    )


def _day_interruption_state_response(runtime_state: RuntimeGameState) -> DayInterruptionStateResponse:
    raw_requests = runtime_state.metadata.get("day_interruption_requests", [])
    requests: list[DayInterruptionRequestResponse] = []
    if isinstance(raw_requests, list):
        for item in raw_requests:
            if not isinstance(item, dict):
                continue
            try:
                requests.append(
                    DayInterruptionRequestResponse(
                        request_id=str(item["request_id"]),
                        actor_id=str(item["actor_id"]),
                        kind=str(item["kind"]),
                        target_id=str(item["target_id"]),
                        accepted_at=float(item["accepted_at"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
    return DayInterruptionStateResponse(
        pending=bool(runtime_state.metadata.get("day_interruption_pending", False)),
        resolved=bool(runtime_state.metadata.get("day_interruption_resolved")),
        requests=tuple(requests),
    )


@router.get(
    "/{room_code}/state",
    response_model=PlayerGameStateResponse | SpectatorStateResponse,
)
def get_player_game_state(
    room_code: str,
    reconnect_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> PlayerGameStateResponse | SpectatorStateResponse:
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)

    try:
        player_session = session_service.get_session(reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    if player.participant_type == "BANNED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Player is banned from the game.")

    # Spectators and demigods intentionally have in_game=False while remaining
    # valid connected participants. Only a normal PLAYER who has left should
    # be rejected here.
    if player.participant_type == "PLAYER" and not player.in_game:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Player is no longer in the game.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("get_player_game_state", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    runtime_player = runtime_state.players.get(player.id)

    if runtime_player is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime player state is unavailable.",
        )

    if runtime_player.participant_type == "SPECTATOR":
        return SpectatorStateResponse(
            game_id=game.id,
            room_code=game.room_code,
            participant_type="SPECTATOR",
            spectators=tuple(
                _public_player_state(candidate)
                for candidate in runtime_state.players.values()
                if candidate.participant_type == "SPECTATOR"
            ),
            active_players=tuple(
                _public_player_state(candidate)
                for candidate in runtime_state.players.values()
                if candidate.participant_type == "PLAYER"
                and candidate.in_game
                and candidate.alive
                and not bool((candidate.metadata or {}).get("late_joiner"))
            ),
            inactive_players=_inactive_public_players(runtime_state),
            morning_announcement=runtime_state.metadata.get(
                "speaker_morning_announcement"
            ),
            day_interruption=_day_interruption_state_response(runtime_state),
            night_resolved=bool(
                runtime_state.metadata.get("night_resolved")
            ),
            day_result_pending=bool(runtime_state.metadata.get("day_result_pending")),
        )

    if runtime_player.participant_type == "DEMIGOD":
        players = tuple(
            _private_player_state(candidate)
            for candidate in runtime_state.players.values()
            if candidate.participant_type in {"PLAYER", "DEMIGOD"}
        )
        known_group_mafia_ids = _known_group_mafia_ids_for_player(runtime_player, runtime_state)
        return PlayerGameStateResponse(
            participant_type=runtime_player.participant_type,
            game_id=game.id, room_code=game.room_code, status=game.status.value,
            round_number=runtime_state.phase_state.round_number,
            phase=runtime_state.phase_state.phase.value, mode=runtime_state.mode,
            ruleset_version=runtime_state.ruleset_version, role_config_version=runtime_state.role_config_version,
            mode_version=runtime_state.mode_version, max_players=runtime_state.max_players,
            player_count=sum(1 for candidate in runtime_state.players.values() if candidate.participant_type == "PLAYER" and candidate.in_game),
            players=tuple(
                _public_player_state(candidate)
                for candidate in runtime_state.players.values()
                if candidate.participant_type == "PLAYER"
                and candidate.in_game
                and candidate.alive
                and not bool((candidate.metadata or {}).get("late_joiner"))
            ),
            inactive_players=_inactive_public_players(runtime_state),
            me=_private_player_state(runtime_player, known_group_mafia_ids=known_group_mafia_ids), day_vote=_day_vote_state_response(runtime_state),
            morning_announcement=runtime_state.metadata.get("speaker_morning_announcement"),
            day_interruption=_day_interruption_state_response(runtime_state),
            night_resolved=bool(runtime_state.metadata.get("night_resolved")),
            day_result_pending=bool(runtime_state.metadata.get("day_result_pending")),
        )

    public_players = tuple(
        _public_player_state(runtime_player)
        for runtime_player in runtime_state.players.values()
        if runtime_player.participant_type == "PLAYER"
        and runtime_player.in_game
        and runtime_player.alive
        and not bool((runtime_player.metadata or {}).get("late_joiner"))
    )

    known_group_mafia_ids = _known_group_mafia_ids_for_player(runtime_player, runtime_state)

    return PlayerGameStateResponse(
        participant_type=runtime_player.participant_type,
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        round_number=runtime_state.phase_state.round_number,
        phase=runtime_state.phase_state.phase.value,
        mode=runtime_state.mode,
        ruleset_version=runtime_state.ruleset_version,
        role_config_version=runtime_state.role_config_version,
        mode_version=runtime_state.mode_version,
        max_players=runtime_state.max_players,
        player_count=len(public_players),
        players=public_players,
        inactive_players=_inactive_public_players(runtime_state),
        me=_private_player_state(runtime_player, known_group_mafia_ids=known_group_mafia_ids),
        day_vote=_day_vote_state_response(runtime_state),
        morning_announcement=runtime_state.metadata.get("speaker_morning_announcement"),
        day_interruption=_day_interruption_state_response(runtime_state),
        night_resolved=bool(runtime_state.metadata.get("night_resolved")),
        day_result_pending=bool(runtime_state.metadata.get("day_result_pending")),
    )


@router.get(
    "/{room_code}/history",
    response_model=GameHistoryResponse,
)
def get_game_history(
    room_code: str,
    reconnect_token: str | None = Query(default=None),
    god_token: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> GameHistoryResponse:
    normalized_room_code = room_code.strip().upper()

    # History is intentionally available to both the God and active players.
    # The previous endpoint only accepted reconnect_token even though the
    # frontend God dashboard has no player reconnect token.
    game = None
    player = None
    if god_token:
        try:
            god_session = GodSessionService(db)
            game_id = god_session.get_session(god_token).game_id
            game = db.query(Game).filter(Game.id == game_id).first()
        except GodSessionServiceError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    elif reconnect_token:
        session_service = PlayerSessionService(db)
        try:
            player_session = session_service.get_session(reconnect_token)
        except PlayerSessionServiceError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        player = player_session.game_player
        game = player.game
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either reconnect_token or god_token is required.",
        )

    if game is None or game.room_code != normalized_room_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    if player is not None:
        if not player.in_game:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Player is no longer in the game.")
        if player.participant_type == "SPECTATOR":
            return GameHistoryResponse(rounds=())

    votes = (db.query(GameVote).filter(GameVote.game_id == game.id)
             .order_by(GameVote.round_number.asc(), GameVote.submitted_at.asc()).all())
    events = (db.query(GameEvent).filter(GameEvent.game_id == game.id,
              GameEvent.event_type.in_(["PLAYER_KILLED", "PLAYER_ELIMINATED"]))
              .order_by(GameEvent.round_number.asc(), GameEvent.created_at.asc()).all())
    message_events = (db.query(GameEvent).filter(
        GameEvent.game_id == game.id,
        GameEvent.event_type.in_(["PLAYER_MUTED", "VILLAGE_SILENCED", "DEAD_ROLES_REVEALED"]),
    ).order_by(GameEvent.round_number.asc(), GameEvent.created_at.asc()).all())
    players = {p.id: p for p in game.players}
    rounds = sorted(set(
        [v.round_number for v in votes]
        + [e.round_number for e in events]
        + [e.round_number for e in message_events]
    ))
    living_view = True if player is None else bool(player.alive)
    result = []
    for rnd in rounds:
        rvotes = tuple(GameHistoryVoteResponse(
            stage=v.stage, voter_id=v.voter_id, voter_name=players[v.voter_id].display_name,
            target_id=v.target_id, target_name=players[v.target_id].display_name
        ) for v in votes if v.round_number == rnd and v.voter_id in players and v.target_id in players)
        rev = [e for e in events if e.round_number == rnd and e.target_id in players]
        villagers = mafia = neutral = 0
        for e in rev:
            target = players[e.target_id]
            category = None
            if target.current_alignment == "VILLAGER": category = "VILLAGER"
            elif target.current_alignment == "MAFIA": category = "MAFIA"
            elif target.current_alignment == "NEUTRAL": category = "NEUTRAL"
            if category == "VILLAGER": villagers += 1
            elif category == "MAFIA": mafia += 1
            elif category == "NEUTRAL": neutral += 1
        round_messages = []
        for event in message_events:
            if event.round_number != rnd:
                continue
            data = event.data if isinstance(event.data, dict) else {}
            message = data.get("message")
            if event.event_type == "DEAD_ROLES_REVEALED":
                dead_roles = data.get("dead_roles")
                if isinstance(dead_roles, list):
                    role_names = [str(role).replace("_", " ") for role in dead_roles]
                    message = f"Speaker revealed dead roles: {', '.join(role_names) if role_names else 'none'}."
            if isinstance(message, str) and message:
                round_messages.append(GameHistoryMessageResponse(
                    message=message,
                    actor_id=event.actor_id,
                    target_id=event.target_id,
                ))

        round_events = tuple(
            GameHistoryEventResponse(
                event_type=e.event_type,
                phase=e.phase,
                target_id=e.target_id,
                target_name=players[e.target_id].display_name,
                reason=(e.data or {}).get("elimination_reason") if isinstance(e.data, dict) else None,
            )
            for e in rev
            if e.target_id in players
        )
        result.append(GameHistoryRoundResponse(
            round_number=rnd, votes=rvotes, players_eliminated=len(rev),
            villagers_eliminated=villagers if living_view else None,
            mafia_eliminated=mafia if living_view else None,
            neutral_eliminated=neutral if living_view else None,
            messages=tuple(round_messages),
            events=round_events,
        ))
    return GameHistoryResponse(rounds=tuple(result))


@router.get(
    "/{room_code}/god/state",
    response_model=GodGameStateResponse,
)
def get_god_game_state(
    room_code: str,
    god_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> GodGameStateResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("get_god_game_state", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    players = tuple(
        _private_player_state(runtime_player)
        for runtime_player in runtime_state.players.values()
        if runtime_player.participant_type != "BANNED"
    )

    player_count = sum(
        1
        for runtime_player in runtime_state.players.values()
        if runtime_player.in_game
    )

    return GodGameStateResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        round_number=runtime_state.phase_state.round_number,
        phase=runtime_state.phase_state.phase.value,
        mode=runtime_state.mode,
        ruleset_version=runtime_state.ruleset_version,
        role_config_version=runtime_state.role_config_version,
        mode_version=runtime_state.mode_version,
        max_players=runtime_state.max_players,
        starting_core_players=runtime_state.starting_core_players,
        god_player_id=runtime_state.god_player_id,
        player_count=player_count,
        players=players,
        replacement_available=bool(runtime_state.metadata.get("last_banned_player_id")),
        inactive_players=_inactive_public_players(runtime_state),
        day_vote=_day_vote_state_response(runtime_state),
        morning_announcement=runtime_state.metadata.get("speaker_morning_announcement"),
        day_interruption=_day_interruption_state_response(runtime_state),
        night_resolved=bool(runtime_state.metadata.get("night_resolved")),
        day_result_pending=bool(runtime_state.metadata.get("day_result_pending")),
        night_resolution_log=tuple(runtime_state.metadata.get("night_resolution_log") or ()),
    )


@router.post(
    "/{room_code}/join",
    response_model=JoinGameResponse,
    status_code=status.HTTP_201_CREATED,
)
async def join_game(
    room_code: str,
    request: JoinGameRequest,
    db: Session = Depends(get_db),
) -> JoinGameResponse:
    normalized_room_code = room_code.strip().upper()
    display_name = request.display_name.strip()

    if not display_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Display name cannot be empty.",
        )

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    if game.status in {GameStatus.GAME_OVER, GameStatus.CANCELLED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Game is no longer accepting new players.",
        )

    active_players = [
        player
        for player in game.players
        if player.in_game and player.participant_type == "PLAYER"
    ]

    joining_as_spectator = game.status != GameStatus.LOBBY

    if not joining_as_spectator and len(active_players) >= game.max_players:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Game is full.",
        )

    normalized_display_name = display_name.casefold()

    if any(
        player.display_name.casefold() == normalized_display_name
        for player in game.players
        if player.in_game
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Display name is already in use in this game.",
        )

    seat = (
        _get_next_spectator_seat(game)
        if joining_as_spectator
        else _get_next_available_seat(game)
    )
    if seat is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No available seat remains in this game.",
        )

    reconnect_token, reconnect_token_hash = _create_reconnect_token()

    player = GamePlayer(
        game=game,
        display_name=display_name,
        seat=seat,
        alive=not joining_as_spectator,
        in_game=not joining_as_spectator,
        participant_type="SPECTATOR" if joining_as_spectator else "PLAYER",
        connection_state="CONNECTED",
        player_metadata={"late_joiner": True} if joining_as_spectator else None,
    )

    session = PlayerSession(
        game_player=player,
        reconnect_token_hash=reconnect_token_hash,
        connected=True,
    )

    db.add(player)
    db.add(session)

    try:
        # Flush first so SQLAlchemy assigns the player ID before the persisted
        # PLAYER_JOINED event references the new player.
        db.flush()
        runtime_state = _get_runtime_game_state(db, game)
        event = GamePersistence(db).record_player_joined(
            state=runtime_state,
            player_id=player.id,
        )
        db.commit()
        db.refresh(player)
        db.refresh(session)
        db.refresh(event)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to join the game.",
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
        runtime_state.players[player.id] = _create_runtime_player_state(
            player,
        )
    except Exception as exc:
        _log_api_exception("join_game", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to initialize runtime player state.",
        ) from exc

    try:
        await publish_game_event(event)
    except Exception as exc:
        # Realtime delivery is best-effort; the durable join event is already committed.
        _log_api_exception("join_game.publish_event", exc, game_id=str(game.id), room_code=game.room_code)

    return JoinGameResponse(
        participant_type=player.participant_type,
        game_id=game.id,
        room_code=game.room_code,
        player_id=player.id,
        session_id=session.id,
        display_name=player.display_name,
        seat=player.seat,
        status=game.status.value,
        reconnect_token=reconnect_token,
    )


@router.post(
    "/{room_code}/god/start-role-assignment",
    response_model=GodTransitionResponse,
)
async def start_role_assignment(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_role_assignment", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_role_assignment()
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_role_assignment", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start role assignment.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/resolve-night",
    response_model=GodNightResolutionResponse,
)
async def resolve_night(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodNightResolutionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_night", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Night resolution is only available during phase 'NIGHT'."
            ),
        )

    already_resolved = (
        db.query(GameEvent)
        .filter(
            GameEvent.game_id == game.id,
            GameEvent.event_type == NIGHT_RESOLVED_EVENT,
            GameEvent.round_number == runtime_state.phase_state.round_number,
        )
        .first()
    )
    if already_resolved is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Night has already been resolved for this round.",
        )

    # GameAction is the durable source of submitted night actions. New night
    # actions remain SUBMITTED until this endpoint is called. Older builds
    # persisted resolved actions, so those records remain readable for
    # compatibility.
    actions = (
        db.query(GameAction)
        .filter(
            GameAction.game_id == game.id,
            GameAction.status.in_(
                [ActionStatus.SUBMITTED, ActionStatus.RESOLVED, ActionStatus.NO_EFFECT]
            ),
        )
        .order_by(GameAction.created_at.asc())
        .all()
    )

    current_round_event_action_ids = {
        event.data.get("action_id")
        for event in db.query(GameEvent)
        .filter(
            GameEvent.game_id == game.id,
            GameEvent.event_type == ACTION_SUBMITTED,
            GameEvent.round_number == runtime_state.phase_state.round_number,
        )
        .all()
        if isinstance(event.data, dict) and event.data.get("action_id")
    }

    round_actions: list[GameAction] = []
    for action in actions:
        result_data = action.result or {}
        persisted_round = result_data.get("round_number")
        if persisted_round is not None:
            try:
                if int(persisted_round) != runtime_state.phase_state.round_number:
                    continue
            except (TypeError, ValueError):
                continue
        elif action.id not in current_round_event_action_ids:
            continue
        round_actions.append(action)

    # A player may resubmit the same power during the night. Resolve only the
    # latest submission for that actor/power, preserving the existing game
    # contract that the last submitted target wins.
    latest_by_key: dict[tuple[str, str], GameAction] = {}
    for action in round_actions:
        result_data = action.result or {}
        action_key = (action.actor_id, action.power_id or str(result_data.get("action_kind", "")))
        latest_by_key[action_key] = action
    round_actions = sorted(latest_by_key.values(), key=lambda action: action.created_at)

    try:
        role_configuration = load_role_configuration()
        power_configuration = load_power_configuration()
    except Exception as exc:
        _log_api_exception("resolve_night.load_configuration", exc, game_id=str(game.id), room_code=game.room_code)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Game configuration is invalid or unavailable.",
        ) from exc

    game_service = GameService(
        session=db,
        role_config=role_configuration,
        power_config=power_configuration,
    )
    resolution_state = deepcopy(runtime_state)
    resolutions: list[ActionResolution] = []
    action_resolution_pairs: list[tuple[GameAction, ActionResolution]] = []

    for action in round_actions:
        result_data = action.result or {}
        try:
            action_kind = ActionKind(result_data.get("action_kind") or action.power_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Persisted night action data is invalid.",
            ) from exc

        metadata = result_data.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}

        intent = ActionIntent(
            actor_id=action.actor_id,
            action_kind=action_kind,
            power_id=(
                result_data.get("power_id")
                if result_data.get("power_id") is not None
                else (action.power_id if action_kind == ActionKind.NIGHT_POWER else None)
            ),
            target_ids=tuple(action.target_ids or ()),
            metadata=metadata,
        )

        if action.status == ActionStatus.SUBMITTED:
            resolution = game_service.resolve_action(
                state=resolution_state,
                intent=intent,
                role_config=role_configuration,
            )
            game_service.apply_resolution_state(
                resolution_state,
                resolution.updated_player_states,
            )
        else:
            try:
                resolution_result = ResolutionResult(
                    outcome=ResolutionOutcome(result_data["outcome"]),
                    actor_id=result_data["actor_id"],
                    action_kind=ActionKind(result_data["action_kind"]),
                    power_id=result_data.get("power_id"),
                    target_ids=tuple(result_data.get("target_ids", ())),
                    successful_targets=tuple(result_data.get("successful_targets", ())),
                    blocked_targets=tuple(result_data.get("blocked_targets", ())),
                    message=result_data.get("message"),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Persisted action resolution data is invalid.",
                ) from exc
            resolution = ActionResolution(
                result=resolution_result,
                effects=tuple(
                    ResolutionEffect(
                        effect_type=effect_data["effect_type"],
                        actor_id=effect_data["actor_id"],
                        target_ids=tuple(effect_data.get("target_ids", ())),
                        data=effect_data.get("data"),
                    )
                    for effect_data in result_data.get("effects", ())
                    if isinstance(effect_data, dict)
                ),
                updated_player_states=None,
            )

        resolutions.append(resolution)
        action_resolution_pairs.append((action, resolution))

    # Group Mafia now resolves through the dedicated shared vote. This keeps
    # the collective kill separate from individual role powers and guarantees
    # that at most one Group Mafia kill enters the night death queue. Legacy
    # GROUP_MAFIA_KILL actions remain supported for older tests/clients, but
    # are ignored when a dedicated Mafia vote has produced a winner.
    group_mafia_players = {
        player.player_id: MafiaVotePlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            team=player.team or "",
        )
        for player in runtime_state.players.values()
    }
    living_group_mafia = [
        player_id
        for player_id, player in group_mafia_players.items()
        if player.alive and player.in_game and player.team == "GROUP_MAFIA"
    ]
    if living_group_mafia:
        primary_rows = (
            db.query(MafiaVote)
            .filter(
                MafiaVote.game_id == game.id,
                MafiaVote.round_number == runtime_state.phase_state.round_number,
                MafiaVote.stage == MafiaVoteStage.PRIMARY,
            )
            .all()
        )

        # The collective Mafia vote is the preferred path. Preserve the
        # existing direct GROUP_MAFIA_KILL action contract as a compatibility
        # path so older clients/tests can still resolve Night.
        has_legacy_group_mafia_kill = any(
            resolution.result.action_kind == ActionKind.GROUP_MAFIA_KILL
            and any(
                effect.effect_type == "GROUP_MAFIA_KILL_ATTEMPT"
                for effect in resolution.effects
            )
            for resolution in resolutions
        )

        if not primary_rows:
            if not has_legacy_group_mafia_kill:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Group Mafia must submit a collective night vote "
                        "before Night can be resolved."
                    ),
                )
        else:
            try:
                primary_round_result = resolve_group_mafia_vote_round(
                    players=group_mafia_players,
                    votes=(
                        MafiaVoteSubmission(
                            voter_id=v.voter_id,
                            target_id=v.target_id,
                        )
                        for v in primary_rows
                    ),
                )
            except MafiaVoteResolutionError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(exc),
                ) from exc

            if primary_round_result.winner_id is None:
                tie_rows = (
                    db.query(MafiaVote)
                    .filter(
                        MafiaVote.game_id == game.id,
                        MafiaVote.round_number == runtime_state.phase_state.round_number,
                        MafiaVote.stage == MafiaVoteStage.TIE_BREAK,
                    )
                    .all()
                )
                if not tie_rows:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "Group Mafia vote is tied. Submit the tie-break "
                            "votes before resolving Night."
                        ),
                    )
                try:
                    group_result = resolve_group_mafia_kill(
                        players=group_mafia_players,
                        first_round_votes=(
                            MafiaVoteSubmission(
                                voter_id=v.voter_id,
                                target_id=v.target_id,
                            )
                            for v in primary_rows
                        ),
                        second_round_votes=(
                            MafiaVoteSubmission(
                                voter_id=v.voter_id,
                                target_id=v.target_id,
                            )
                            for v in tie_rows
                        ),
                    )
                except MafiaVoteResolutionError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=str(exc),
                    ) from exc
            else:
                group_result = GroupMafiaKillResult(
                    selected_target_id=primary_round_result.winner_id,
                    first_round=primary_round_result,
                    second_round=None,
                    reason="A unique highest-vote target was selected.",
                )

            if group_result.selected_target_id is not None:
                resolutions = [
                    resolution
                    for resolution in resolutions
                    if not any(
                        effect.effect_type == "GROUP_MAFIA_KILL_ATTEMPT"
                        for effect in resolution.effects
                    )
                ]
                resolutions.append(
                    ActionResolution(
                        result=ResolutionResult(
                            outcome=ResolutionOutcome.SUCCESS,
                            actor_id=living_group_mafia[0],
                            action_kind=ActionKind.GROUP_MAFIA_KILL,
                            power_id="group_mafia_kill",
                            target_ids=(group_result.selected_target_id,),
                            successful_targets=(group_result.selected_target_id,),
                            blocked_targets=(),
                            message="Group Mafia collective kill target selected.",
                        ),
                        effects=(
                            ResolutionEffect(
                                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                                actor_id=living_group_mafia[0],
                                target_ids=(group_result.selected_target_id,),
                                data={
                                    "killer_power_id": "group_mafia_kill",
                                    "collective_vote": True,
                                },
                            ),
                        ),
                        updated_player_states=None,
                    )
                )

    service = NightResolutionService(runtime_state)
    runtime_snapshot = snapshot_runtime_state(runtime_state)

    public_night_events: list[GameEvent] = []
    try:
        response = service.resolve(tuple(resolutions))
        runtime_state.metadata["night_resolved"] = True
        persistence = GamePersistence(db)

        player_names = {
            player.player_id: player.display_name
            for player in runtime_state.players.values()
        }
        resolution_log: list[dict] = []
        for resolution in response.action_resolutions:
            resolution_log.append({
                "actor_id": resolution.result.actor_id,
                "actor_name": player_names.get(resolution.result.actor_id, resolution.result.actor_id),
                "action_kind": resolution.result.action_kind.value,
                "power_id": resolution.result.power_id,
                "target_ids": list(resolution.result.target_ids),
                "target_names": [player_names.get(pid, pid) for pid in resolution.result.target_ids],
                "successful_targets": list(resolution.result.successful_targets),
                "blocked_targets": list(resolution.result.blocked_targets),
                "outcome": resolution.result.outcome.value,
                "message": resolution.result.message,
                "effects": _effects_to_dict(resolution.effects),
            })
        for death in response.finalized_deaths:
            resolution_log.append({
                "entry_type": "DEATH",
                "victim_id": death.victim_id,
                "victim_name": player_names.get(death.victim_id, death.victim_id),
                "cause": death.cause.value,
                "primary_source_id": death.primary_source_id,
                "primary_source_name": player_names.get(death.primary_source_id, death.primary_source_id) if death.primary_source_id else None,
                "contributing_source_ids": list(death.contributing_source_ids),
                "metadata": dict(death.metadata),
            })
        runtime_state.metadata["night_resolution_log"] = resolution_log[-100:]

        # Persist the final result only now. Investigation/check results and
        # blocked-action outcomes therefore do not exist as finalized action
        # results before God clicks Resolve Night.
        for resolution in response.action_resolutions:
            candidates = [
                action for action, original in action_resolution_pairs
                if original.result.actor_id == resolution.result.actor_id
                and original.result.action_kind == resolution.result.action_kind
                and original.result.power_id == resolution.result.power_id
                and original.result.target_ids == resolution.result.target_ids
            ]
            if not candidates:
                continue
            action = candidates[-1]
            result_data = {
                **_resolution_result_to_dict(resolution.result),
                "round_number": runtime_state.phase_state.round_number,
                "metadata": dict((action.result or {}).get("metadata") or {}),
                "effects": _effects_to_dict(resolution.effects),
            }
            persistence.update_action_result(
                action=action,
                status=ActionStatus.RESOLVED if resolution.result.outcome == ResolutionOutcome.SUCCESS else (ActionStatus.NO_EFFECT if resolution.result.outcome == ResolutionOutcome.NO_EFFECT else ActionStatus.INVALID),
                result=result_data,
            )

        confirmed_kills_by_actor: dict[str, list[str]] = {}
        for death in response.finalized_deaths:
            sources = set(death.contributing_source_ids)
            if death.primary_source_id:
                sources.add(death.primary_source_id)
            for source_id in sources:
                confirmed_kills_by_actor.setdefault(source_id, []).append(death.victim_id)

        for resolution in response.action_resolutions:
            actor = runtime_state.players.get(resolution.result.actor_id)
            if actor is None:
                continue
            metadata: dict[str, object] = {}
            for action, original in action_resolution_pairs:
                if (
                    original.result.actor_id == resolution.result.actor_id
                    and original.result.action_kind == resolution.result.action_kind
                    and original.result.power_id == resolution.result.power_id
                    and original.result.target_ids == resolution.result.target_ids
                ):
                    metadata = dict((action.result or {}).get("metadata") or {})
                    break
            entry = build_action_history_entry(
                actor_id=actor.player_id,
                actor_display_name=actor.display_name,
                round_number=runtime_state.phase_state.round_number,
                phase=runtime_state.phase_state.phase.value,
                result=resolution.result,
                effects=resolution.effects,
                metadata=metadata,
                confirmed_kill_target_ids=tuple(confirmed_kills_by_actor.get(actor.player_id, ())),
            )
            append_action_history(actor, entry)

        persistence.synchronize_state(runtime_state)

        persisted_death_events = [
            persistence.record_player_killed(
                state=runtime_state,
                player_id=death.victim_id,
                death_info={
                    "cause": death.cause.value,
                    "primary_source_id": death.primary_source_id,
                    "contributing_source_ids": list(
                        death.contributing_source_ids
                    ),
                    "successful_kill": death.successful_kill,
                    "prevented": death.prevented,
                    "metadata": death.metadata,
                },
                actor_id=death.primary_source_id,
            )
            for death in response.finalized_deaths
        ]

        night_resolved_event = GameEvent(
            game_id=game.id,
            event_type=NIGHT_RESOLVED_EVENT,
            round_number=runtime_state.phase_state.round_number,
            phase=runtime_state.phase_state.phase.value,
            data={
                "processed_action_count": response.processed_action_count,
                "finalized_death_ids": [
                    death.victim_id
                    for death in response.finalized_deaths
                ],
            },
        )
        db.add(night_resolved_event)
        db.commit()
    except NightResolutionServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        restore_runtime_state(runtime_state, runtime_snapshot)
        logger.exception(
            "Night resolution failed",
            extra={
                "game_id": str(game.id),
                "room_code": game.room_code,
                "round_number": runtime_state.phase_state.round_number,
                "phase": runtime_state.phase_state.phase.value,
                "processed_action_count": len(resolutions),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve night.",
        ) from exc

    await publish_game_events([*persisted_death_events, *public_night_events])

    return GodNightResolutionResponse(
        game_id=game.id,
        room_code=game.room_code,
        round_number=runtime_state.phase_state.round_number,
        phase=runtime_state.phase_state.phase.value,
        status=game.status.value,
        processed_action_count=response.processed_action_count,
        finalized_death_ids=tuple(
            death.victim_id for death in response.finalized_deaths
        ),
        resolution_log=tuple(runtime_state.metadata.get("night_resolution_log") or ()),
    )


@router.post(
    "/{room_code}/god/pause",
    response_model=GodTransitionResponse,
)
async def pause_game(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
        runtime_state = _get_runtime_game_state(db, game)
        service = GameApplicationService(
            session=db,
            state=runtime_state,
        )
        response = service.pause()
        db.commit()
    except GodAuthorizationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("pause_game", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to pause game.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/resume",
    response_model=GodTransitionResponse,
)
async def resume_game(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    previous_event_ids = _event_ids_for_game(db, game.id)
    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
        runtime_state = _get_runtime_game_state(db, game)
        service = GameApplicationService(
            session=db,
            state=runtime_state,
        )
        if runtime_state.phase_state.phase != GamePhase.PAUSED:
            raise GameApplicationServiceError(
                "Game is not currently paused."
            )
        response = service.resume()
        db.commit()
    except GodAuthorizationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("resume_game", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resume game.",
        ) from exc

    await publish_game_events(
        _new_events_for_game(db, game.id, previous_event_ids)
    )

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/end",
    response_model=GodTransitionResponse,
)
async def end_game(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
        runtime_state = _get_runtime_game_state(db, game)
        service = GameApplicationService(
            session=db,
            state=runtime_state,
        )
        response = service.end_game()
        db.commit()
    except GodAuthorizationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("end_game", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to end game.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/cancel",
    response_model=GodTransitionResponse,
)
async def cancel_game(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
        runtime_state = _get_runtime_game_state(db, game)
        service = GameApplicationService(
            session=db,
            state=runtime_state,
        )
        response = service.cancel_game()
        db.commit()
    except GodAuthorizationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("cancel_game", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to cancel game.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/start-morning",
    response_model=GodTransitionResponse,
)
async def start_morning(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_morning", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    pending_sacrifice = runtime_state.metadata.get("granny_sacrifice_pending")
    if isinstance(pending_sacrifice, dict) and not pending_sacrifice.get("resolved"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Granny's Group Mafia sacrifice vote must be resolved before Morning can start.",
        )

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_morning()

        morning_announcement = runtime_state.metadata.get("speaker_morning_announcement")
        morning_events = []
        if isinstance(morning_announcement, dict) and morning_announcement.get("dead_roles") is not None:
            persistence = GamePersistence(db)
            morning_events.append(
                persistence.append_event(
                    state=runtime_state,
                    event_type="DEAD_ROLES_REVEALED",
                    actor_id=morning_announcement.get("speaker_id"),
                    data={
                        "dead_roles": list(morning_announcement.get("dead_roles") or []),
                        "dead_role_counts": dict(morning_announcement.get("dead_role_counts") or {}),
                    },
                )
            )
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_morning", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start morning.",
        ) from exc

    await publish_game_state(runtime_state)
    if morning_events:
        await publish_game_events(morning_events)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/start-victory-check",
    response_model=GodTransitionResponse,
)
async def start_victory_check(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_victory_check", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_victory_check()
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_victory_check", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start victory check.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/participant",
    response_model=GodParticipantUpdateResponse,
)
async def update_participant_type(
    room_code: str, request: GodParticipantUpdateRequest, db: Session = Depends(get_db)
) -> GodParticipantUpdateResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
        runtime_state = _get_runtime_game_state(db, game)
    except (GodAuthorizationServiceError, Exception) as exc:
        if isinstance(exc, GodAuthorizationServiceError):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Runtime game state is unavailable.") from exc
    player = runtime_state.players.get(request.player_id)
    if player is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Player not found.")
    if request.participant_type == "DEMIGOD":
        player.participant_type = "DEMIGOD"
        player.in_game = False
        player.alive = False
    else:
        player.participant_type = "SPECTATOR"
        player.in_game = False
        player.alive = False
    GamePersistence(db).synchronize_player(runtime_state, player)
    db.commit()
    await publish_game_state(runtime_state)
    return GodParticipantUpdateResponse(game_id=game.id, room_code=game.room_code, player_id=player.player_id, participant_type=player.participant_type)


@router.post(
    "/{room_code}/god/remove-player",
    response_model=LeaveGameResponse,
)
async def god_remove_player(
    room_code: str,
    request: GodRemovePlayerRequest,
    db: Session = Depends(get_db),
) -> LeaveGameResponse:
    """Allow the God to ban/remove a player at any game phase, including LOBBY."""
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    if game.status in {GameStatus.GAME_OVER, GameStatus.CANCELLED}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Game is no longer active.")
    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
        response = PlayerLifecycleService(db).ban_player(
            state=runtime_state,
            player_id=request.player_id,
        )
        GamePersistence(db).synchronize_game(runtime_state)
        db.commit()
    except PlayerLifecycleServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        _log_api_exception("god_remove_player", exc)
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Unable to remove player from game.") from exc

    await publish_game_state(runtime_state)
    return LeaveGameResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        player_id=response.player_id,
        display_name=response.display_name,
        seat=response.seat,
        in_game=response.in_game,
        alive=response.alive,
        left_at=response.left_at.isoformat(),
    )


@router.post(
    "/{room_code}/god/assign-late-role",
    response_model=GodLateRoleAssignmentResponse,
)
async def assign_late_role(
    room_code: str, request: GodLateRoleAssignmentRequest, db: Session = Depends(get_db)
) -> GodLateRoleAssignmentResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
        runtime_state = _get_runtime_game_state(db, game)
        role_config = load_role_configuration()
        power_config = load_power_configuration()
        validate_configuration_references(role_config, power_config)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        _log_api_exception("assign_late_role", exc)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Game configuration is invalid or unavailable.") from exc
    player = runtime_state.players.get(request.player_id)
    if player is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Player not found.")
    if player.participant_type not in {"SPECTATOR", "DEMIGOD"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only spectators or demigods can be assigned as players.")
    if sum(1 for p in runtime_state.players.values() if p.participant_type == "PLAYER" and p.in_game) >= runtime_state.max_players:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Game is full.")
    role_map = {role.id: role for role in role_config.roles}
    role = role_map.get(request.role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown role.")
    available_ids = set(role_config.modes.normal.villager_roles + role_config.modes.normal.mafia_roles + role_config.modes.normal.neutral_roles) if game.mode == "normal" else set(role_config.modes.turbo.villager_roles + role_config.modes.turbo.mafia_roles + role_config.modes.turbo.neutral_roles) if game.mode == "turbo" else set(role_map)
    if request.role_id not in available_ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Role is not available in this game mode.")
    if role.unique and any(p.current_role == role.id and p.in_game for p in runtime_state.players.values()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Unique role '{role.id}' is already assigned.")

    replacement = None
    if request.use_last_removed_history:
        replacement_id = runtime_state.metadata.get("last_banned_player_id")
        if not isinstance(replacement_id, str):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No recently removed player is available for replacement.")
        replacement = runtime_state.players.get(replacement_id)
        if replacement is None or replacement.participant_type != "BANNED":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The most recently removed player is no longer available for replacement.")

    from app.engine.role_assignment import AssignedRole
    initial = initialize_role_state(AssignedRole(player_id=player.player_id, role_id=role.id), role_config, power_config)

    # A replacement keeps the spectator's account/session identity but inherits
    # the removed player's role/action history and visual seat. This is the
    # same continuity principle as a resurrection: the new participant takes
    # over the old player's game slot without reviving the banned identity.
    inherited_role_history = list(replacement.role_history or []) if replacement else []
    inherited_action_history = list(replacement.action_history or []) if replacement else []
    if replacement:
        inherited_role_history.append({
            "role": role.id,
            "source": "GOD_REPLACEMENT",
            "replaced_player_id": replacement.player_id,
        })

        # Preserve the old seat without violating the (game_id, seat) unique
        # constraint by first moving the banned historical row to a temporary
        # seat, then assigning its former seat to the replacement.
        persisted_replacement = (
            db.query(GamePlayer)
            .filter(GamePlayer.id == replacement.player_id, GamePlayer.game_id == game.id)
            .first()
        )
        persisted_player = (
            db.query(GamePlayer)
            .filter(GamePlayer.id == player.player_id, GamePlayer.game_id == game.id)
            .first()
        )
        if persisted_replacement is None or persisted_player is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Replacement player record not found.")
        old_seat = replacement.seat
        temporary_seat = max(
            [candidate.seat for candidate in runtime_state.players.values()] + [game.max_players]
        ) + 1000
        replacement.seat = temporary_seat
        persisted_replacement.seat = temporary_seat
        db.flush()
        player.seat = old_seat
        persisted_player.seat = old_seat
        db.flush()

    player.participant_type = "PLAYER"
    player.in_game = True
    player.alive = True
    player.metadata = dict(player.metadata or {})
    player.metadata.pop("late_joiner", None)
    if replacement:
        player.metadata["replacement_of"] = replacement.player_id
    player.original_role = replacement.original_role if replacement else initial.original_role
    player.current_role = initial.current_role
    player.original_alignment = replacement.original_alignment if replacement else initial.original_alignment
    player.current_alignment = initial.current_alignment
    player.team = initial.team
    player.statuses = list(initial.statuses)
    player.powers = initial.powers
    player.role_history = inherited_role_history if replacement else list(initial.role_history)
    player.action_history = inherited_action_history
    player.death_info = None
    if replacement:
        runtime_state.metadata["last_banned_player_id"] = None
    GamePersistence(db).synchronize_player(runtime_state, player)
    GamePersistence(db).synchronize_game(runtime_state)
    if replacement:
        GamePersistence(db).synchronize_player(runtime_state, replacement)
    db.commit()
    await publish_game_state(runtime_state)
    return GodLateRoleAssignmentResponse(game_id=game.id, room_code=game.room_code, player_id=player.player_id, role_id=role.id, participant_type=player.participant_type, phase=runtime_state.phase_state.phase.value)


@router.post(
    "/{room_code}/god/update-round-zero-roles",
    response_model=GodRoundZeroRoleUpdateResponse,
)
async def update_round_zero_roles(
    room_code: str,
    request: GodSetupRolesRequest,
    db: Session = Depends(get_db),
) -> GodRoundZeroRoleUpdateResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")

    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
        runtime_state = _get_runtime_game_state(db, game)
        rules = load_game_rules()
        role_configuration = load_role_configuration()
        power_configuration = load_power_configuration()
        validate_configuration_references(role_configuration, power_configuration)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        _log_api_exception("update_round_zero_roles", exc)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Game configuration or runtime state is unavailable.") from exc

    active_player_ids = [
        player_id
        for player_id, player in runtime_state.players.items()
        if player.in_game and player.participant_type == "PLAYER"
    ]
    assignments = tuple(
        AssignedRole(player_id=assignment.player_id, role_id=assignment.role_id)
        for assignment in request.assignments
    )

    try:
        assignment_result = assign_roles_manually(
            assignments=assignments,
            config=role_configuration,
            rules=rules,
            mode=game.mode,
            player_ids=active_player_ids,
        )
        response = GameApplicationService(
            session=db,
            state=runtime_state,
        ).update_round_zero_roles(
            assignment_result=assignment_result,
            role_config=role_configuration,
            power_config=power_configuration,
        )
        db.commit()
    except RoleAssignmentError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        _log_api_exception("update_round_zero_roles", exc)
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Unable to update Round 0 roles.") from exc

    await publish_game_state(runtime_state)

    return GodRoundZeroRoleUpdateResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=runtime_state.phase_state.phase.value,
        phase=runtime_state.phase_state.phase.value,
        round_number=runtime_state.phase_state.round_number,
        starting_core_players=response.starting_core_players,
        assignment_count=len(assignment_result.assignments),
    )


@router.post(
    "/{room_code}/god/setup-roles",
    response_model=GodSetupRolesResponse,
)
async def setup_roles(
    room_code: str,
    request: GodSetupRolesRequest,
    db: Session = Depends(get_db),
) -> GodSetupRolesResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    previous_event_ids = _event_ids_for_game(db, game.id)
    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("setup_roles", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    active_player_ids = [
        player_id
        for player_id, player in runtime_state.players.items()
        if player.in_game
    ]

    assignments = tuple(
        AssignedRole(
            player_id=assignment.player_id,
            role_id=assignment.role_id,
        )
        for assignment in request.assignments
    )

    try:
        rules = load_game_rules()
        role_configuration = load_role_configuration()
        power_configuration = load_power_configuration()

        validate_configuration_references(
            role_configuration,
            power_configuration,
        )

        assignment_result = assign_roles_manually(
            assignments=assignments,
            config=role_configuration,
            rules=rules,
            mode=game.mode,
            player_ids=active_player_ids,
        )
    except RoleAssignmentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("setup_roles", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Game configuration is invalid or unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.setup_roles_and_start_round_zero(
            assignment_result=assignment_result,
            role_config=role_configuration,
            power_config=power_configuration,
        )
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("setup_roles", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to set up roles.",
        ) from exc

    await publish_game_events(
        _new_events_for_game(db, game.id, previous_event_ids)
    )

    return GodSetupRolesResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
        starting_core_players=response.starting_core_players,
        assignment_count=len(assignment_result.assignments),
    )



@router.post(
    "/{room_code}/god/start-night",
    response_model=GodTransitionResponse,
)
async def start_night(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodTransitionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_night", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_night()
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_night", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start night.",
        ) from exc

    await publish_game_state(runtime_state)

    return GodTransitionResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=response.transition.new_phase.value,
        round_number=response.transition.new_round_number,
    )


@router.post(
    "/{room_code}/god/resolve-victory-check",
    response_model=GodVictoryCheckResponse,
)
async def resolve_victory_check(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodVictoryCheckResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    previous_event_ids = _event_ids_for_game(db, game.id)
    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_victory_check", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.resolve_victory_check()
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("resolve_victory_check", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve victory check.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        # Realtime delivery is best-effort; the durable action/event is already committed.
        _log_api_exception("resolve_victory_check.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    result = response.result
    evaluation = result.evaluation

    return GodVictoryCheckResponse(
        game_id=game.id,
        room_code=game.room_code,
        status=game.status.value,
        phase=result.transition.new_phase.value,
        round_number=result.transition.new_round_number,
        outcome=evaluation.outcome.value,
        living_mafia=evaluation.living_mafia,
        living_villagers=evaluation.living_villagers,
        living_core_players=evaluation.living_core_players,
        check_activated=evaluation.check_activated,
        activation_threshold=evaluation.activation_threshold,
        mafia_ratio_met=evaluation.mafia_ratio_met,
        all_mafia_eliminated=evaluation.all_mafia_eliminated,
    )


@router.post(
    "/{room_code}/god/day-vote/start-top-group",
    response_model=GodDayVoteStartResponse,
)
async def start_day_vote_top_group(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteStartResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_day_vote_top_group", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.start_top_group()
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_started(
            state=runtime_state,
            stage=response.stage.value,
        )
        db.commit()
    except DayVoteApplicationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_day_vote_top_group", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Top Group voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("start_day_vote_top_group.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteStartResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=response.stage,
    )


@router.post(
    "/{room_code}/god/day-vote/resolve-top-group",
    response_model=GodDayVoteTopGroupResponse,
)
async def resolve_day_vote_top_group(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteTopGroupResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_day_vote_top_group", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.resolve_top_group()
        result = response.result
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_resolved(
            state=runtime_state,
            stage=result.stage.value,
            data={"legal_candidate_ids": list(result.legal_candidate_ids), "vote_counts": dict(result.vote_counts), "top_group_ids": list(result.top_group_ids), "complete": result.complete},
        )
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("resolve_day_vote_top_group", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Top Group voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("resolve_day_vote_top_group.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteTopGroupResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=result.stage,
        legal_candidate_ids=result.legal_candidate_ids,
        vote_counts=result.vote_counts,
        top_group_ids=result.top_group_ids,
        complete=result.complete,
    )


@router.post(
    "/{room_code}/god/day-vote/start-final",
    response_model=GodDayVoteStartResponse,
)
async def start_day_vote_final(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteStartResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_day_vote_final", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.start_final()
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_started(
            state=runtime_state,
            stage=response.stage.value,
        )
        db.commit()
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_day_vote_final", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Final voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("start_day_vote_final.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteStartResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=response.stage,
    )


@router.post(
    "/{room_code}/god/day-vote/resolve-final",
    response_model=GodDayVoteFinalResponse,
)
async def resolve_day_vote_final(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteFinalResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_day_vote_final", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.resolve_final()
        result = response.result
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_resolved(
            state=runtime_state,
            stage=result.stage.value,
            data={"candidate_ids": list(result.candidate_ids), "vote_counts": dict(result.vote_counts), "tied_ids": list(result.tied_ids), "elimination_ids": list(result.elimination_ids), "requires_tie_break": result.requires_tie_break, "complete": result.complete},
        )
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("resolve_day_vote_final", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Final voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("resolve_day_vote_final.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteFinalResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=result.stage,
        candidate_ids=result.candidate_ids,
        vote_counts=result.vote_counts,
        tied_ids=result.tied_ids,
        elimination_ids=result.elimination_ids,
        requires_tie_break=result.requires_tie_break,
        complete=result.complete,
    )


@router.post(
    "/{room_code}/god/day-vote/start-tie-break",
    response_model=GodDayVoteStartResponse,
)
async def start_day_vote_tie_break(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteStartResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("start_day_vote_tie_break", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.start_tie_break()
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_started(
            state=runtime_state,
            stage=response.stage.value,
        )
        db.commit()
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("start_day_vote_tie_break", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Tie-Break voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("start_day_vote_tie_break.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteStartResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=response.stage,
    )


@router.post(
    "/{room_code}/god/day-vote/resolve-tie-break",
    response_model=GodDayVoteTieBreakResponse,
)
async def resolve_day_vote_tie_break(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteTieBreakResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_day_vote_tie_break", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.resolve_tie_break()
        result = response.result
        persistence = GamePersistence(db)
        persistence.synchronize_state(runtime_state)
        persistence.record_vote_resolved(
            state=runtime_state,
            stage=result.stage.value,
            data={"candidate_ids": list(result.candidate_ids), "vote_counts": dict(result.vote_counts), "tied_ids": list(result.tied_ids), "elimination_ids": list(result.elimination_ids), "complete": result.complete},
        )
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("resolve_day_vote_tie_break", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Tie-Break voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("resolve_day_vote_tie_break.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    return GodDayVoteTieBreakResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=result.stage,
        candidate_ids=result.candidate_ids,
        vote_counts=result.vote_counts,
        tied_ids=result.tied_ids,
        elimination_ids=result.elimination_ids,
        complete=result.complete,
    )


@router.post(
    "/{room_code}/god/day-interruption/resolve",
    response_model=GodDayInterruptionResponse,
)
async def resolve_day_interruption(
    room_code: str,
    request: GodDayInterruptionDecisionRequest,
    db: Session = Depends(get_db),
) -> GodDayInterruptionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)
    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("resolve_day_interruption", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)
    service = DayInterruptionApplicationService(
        session=db,
        state=runtime_state,
    )
    runtime_snapshot = snapshot_runtime_state(runtime_state)

    try:
        response = service.resolve_with_god_decision(
            winning_request_id=request.winning_request_id,
        )
        db.commit()
    except DayInterruptionApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        restore_runtime_state(runtime_state, runtime_snapshot)
        logger.exception(
            "Daytime interruption resolution failed",
            extra={
                "game_id": str(game.id),
                "room_code": game.room_code,
                "round_number": runtime_state.phase_state.round_number,
                "phase": runtime_state.phase_state.phase.value,
                "winning_request_id": request.winning_request_id,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve daytime interruption.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception as exc:
        _log_api_exception("resolve_day_interruption.publish_events", exc, game_id=str(game.id), room_code=game.room_code)

    resolution = response.resolution
    return GodDayInterruptionResponse(
        game_id=game.id,
        room_code=game.room_code,
        round_number=runtime_state.phase_state.round_number,
        outcome=resolution.outcome.value,
        winning_request_id=resolution.winning_request_id,
        winning_actor_id=resolution.winning_actor_id,
        winning_target_id=resolution.winning_target_id,
        phase=response.phase.value,
        requires_god_decision=resolution.requires_god_decision,
    )


@router.post(
    "/{room_code}/god/day-vote/complete",
    response_model=GodDayVoteCompletionResponse,
)
async def complete_day_vote(
    room_code: str,
    request: GodDayVoteCompletionRequest,
    db: Session = Depends(get_db),
) -> GodDayVoteCompletionResponse:
    normalized_room_code = room_code.strip().upper()

    game = (
        db.query(Game)
        .filter(Game.room_code == normalized_room_code)
        .first()
    )

    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    authorization_service = GodAuthorizationService(db)

    try:
        authorization_service.authorize(
            god_token=request.god_token,
            game_id=game.id,
        )
    except GodAuthorizationServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if request.stage not in (VoteStage.FINAL, VoteStage.TIE_BREAK):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Day-vote completion can only follow Final or Tie-Break voting.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("complete_day_vote", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = _create_day_vote_service(db, runtime_state)

    try:
        if request.stage == VoteStage.FINAL:
            result_response = service.resolve_final()

            if result_response.result.requires_tie_break:
                GamePersistence(db).synchronize_state(runtime_state)
                db.commit()
                await publish_game_state(runtime_state)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Final voting requires a Tie-Break before the day can be completed.",
                )

            completion = service.complete_day_vote(
                stage=result_response.result.stage,
                result=result_response.result,
            )
        else:
            result_response = service.resolve_tie_break()
            completion = service.complete_day_vote(
                stage=result_response.result.stage,
                result=result_response.result,
            )

        game_service = GameApplicationService(
            session=db,
            state=runtime_state,
        )

        # Victory is evaluated only at the dedicated Victory Check phase.
        # A completed day vote always advances to Night; this preserves the
        # required Day -> Night -> Morning -> Victory Check boundary.
        transition = game_service.start_night()
        GamePersistence(db).synchronize_state(runtime_state)
        db.commit()
    except HTTPException:
        raise
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("complete_day_vote", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to complete daytime voting.",
        ) from exc

    await publish_game_events(completion.elimination.elimination_events)
    await publish_game_state(runtime_state)

    return GodDayVoteCompletionResponse(
        game_id=completion.game_id,
        room_code=game.room_code,
        round_number=completion.round_number,
        stage=completion.stage.value,
        elimination_ids=completion.elimination.elimination_ids,
        status=game.status.value,
        phase=(transition.transition.new_phase.value if transition is not None else runtime_state.phase_state.phase.value),
    )


@router.post(
    "/{room_code}/survivor-replacement",
    response_model=SurvivorReplacementResponse,
)
async def submit_survivor_replacement(
    room_code: str,
    request: SurvivorReplacementRequest,
    db: Session = Depends(get_db),
) -> SurvivorReplacementResponse:
    """Apply the Survivor's one-time replacement before Final voting starts."""
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)
    try:
        player_session = session_service.get_session(request.reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("submit_survivor_replacement", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    if runtime_state.phase_state.round_number == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Survivor replacement cannot be used during Round 0.",
        )

    if runtime_state.phase_state.phase != GamePhase.DAY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Survivor replacement is only available during the day phase.",
        )

    runtime_player = runtime_state.players.get(player.id)
    if runtime_player is None or not runtime_player.in_game:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Player is no longer in the game.",
        )
    if not runtime_player.alive:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dead players cannot use Survivor replacement.",
        )
    if runtime_player.connection_state == "DISCONNECTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Disconnected players cannot use Survivor replacement.",
        )
    if runtime_player.current_role != "survivor":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only the current Survivor can use Survivor replacement.",
        )

    survivor_power = (
        runtime_player.powers.get("replace_final_vote_slot")
        if isinstance(runtime_player.powers, dict)
        else None
    )
    if not isinstance(survivor_power, dict) or survivor_power.get("enabled") is False:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Survivor replacement power is not currently available.",
        )
    uses_remaining = survivor_power.get("uses_remaining")
    if isinstance(uses_remaining, int) and uses_remaining <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Survivor replacement has no uses remaining.",
        )

    if runtime_state.metadata.get("day_interruption_pending"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Survivor replacement is paused while a daytime interruption awaits resolution.",
        )
    if runtime_state.metadata.get("day_interruption_resolved"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting was cancelled because a daytime interruption ended the day.",
        )

    runtime_snapshot = snapshot_runtime_state(runtime_state)
    service = _create_day_vote_service(db, runtime_state)

    try:
        response = service.apply_survivor_replacement(
            survivor_id=player.id,
            replacement_id=request.replacement_id,
        )

        # The Survivor's active power is a once-per-round power. The domain
        # service records the voting-state usage; mirror that consumption in
        # the player's power state so the normal power-state lifecycle and UI
        # agree with the voting state.
        updated_power = dict(survivor_power)
        if isinstance(uses_remaining, int):
            updated_power["uses_remaining"] = max(0, uses_remaining - 1)
            if updated_power["uses_remaining"] == 0:
                updated_power["enabled"] = False
        runtime_player.powers = dict(runtime_player.powers or {})
        runtime_player.powers["replace_final_vote_slot"] = updated_power

        GamePersistence(db).synchronize_state(runtime_state)
        db.commit()
    except DayVoteApplicationServiceError as exc:
        db.rollback()
        restore_runtime_state(runtime_state, runtime_snapshot)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        restore_runtime_state(runtime_state, runtime_snapshot)
        logger.exception(
            "Survivor replacement failed",
            extra={
                "game_id": str(game.id),
                "room_code": game.room_code,
                "player_id": str(player.id),
                "replacement_id": request.replacement_id,
                "round_number": runtime_state.phase_state.round_number,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to apply Survivor replacement.",
        ) from exc

    await publish_game_state(runtime_state)

    result = response.result
    return SurvivorReplacementResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        survivor_id=result.survivor_id,
        replacement_id=result.replacement_id,
        original_candidate_ids=tuple(result.original_candidate_ids),
        final_candidate_ids=tuple(result.final_candidate_ids),
    )


@router.post(
    "/{room_code}/vote",
    response_model=DayVoteResponseModel,
)
async def submit_day_vote(
    room_code: str,
    request: DayVoteRequest,
    db: Session = Depends(get_db),
) -> DayVoteResponseModel:
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)

    try:
        player_session = session_service.get_session(
            request.reconnect_token,
        )
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("submit_day_vote", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    if runtime_state.phase_state.phase != GamePhase.DAY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting is only available during the day phase.",
        )

    if runtime_state.metadata.get("day_interruption_pending"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting is paused while a King/Suicide Bomber interruption awaits resolution.",
        )

    if runtime_state.metadata.get("day_interruption_resolved"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting was cancelled because a daytime interruption ended the day.",
        )

    runtime_player = runtime_state.players.get(player.id)
    if runtime_player is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Player is no longer in the game.",
        )

    if not runtime_player.in_game:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Player is no longer in the game.",
        )

    if not runtime_player.alive:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dead players cannot submit votes.",
        )

    if runtime_player.connection_state == "DISCONNECTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Disconnected players cannot submit votes.",
        )

    voting_state = runtime_state.day_vote_state

    if voting_state.active_stage is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting is not open right now.",
        )

    if request.stage.value != voting_state.active_stage:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{_day_vote_stage_display(request.stage)} voting "
                "is not the active voting stage."
            ),
        )

    selected_target_ids = list(request.target_ids)
    if not selected_target_ids and request.target_id:
        selected_target_ids = [request.target_id]

    # Checkbox voting permits any number of legal candidates, including self.
    # Duplicate IDs are meaningless and are rejected rather than counted twice.
    if not selected_target_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Select at least one player to vote for.",
        )
    if len(selected_target_ids) != len(set(selected_target_ids)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A player cannot be selected more than once.",
        )

    legal_candidates = set(_legal_day_vote_candidate_ids(runtime_state))
    illegal_targets = [
        target_id for target_id in selected_target_ids
        if target_id not in legal_candidates
    ]
    if illegal_targets:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Selected target(s) are not legal candidates for this "
                "voting stage: " + ", ".join(illegal_targets)
            ),
        )

    service = DayVoteService(db)

    try:
        response = service.submit_votes(
            game_id=game.id,
            round_number=runtime_state.phase_state.round_number,
            stage=request.stage,
            voter_id=player.id,
            target_ids=selected_target_ids,
        )

        history = list(runtime_player.action_history or [])
        history = [
            item for item in history
            if not (
                isinstance(item, dict)
                and item.get("action_kind") == "DAY_VOTE"
                and item.get("round_number") == runtime_state.phase_state.round_number
                and (item.get("metadata") or {}).get("stage") == request.stage
            )
        ]
        vote_result = ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id=runtime_player.player_id,
            action_kind=ActionKind.DAY_VOTE,
            target_ids=tuple(selected_target_ids),
            successful_targets=tuple(selected_target_ids),
            message="Day votes submitted.",
        )
        history.append(
            build_action_history_entry(
                actor_id=runtime_player.player_id,
                actor_display_name=runtime_player.display_name,
                round_number=runtime_state.phase_state.round_number,
                phase=runtime_state.phase_state.phase.value,
                result=vote_result,
                metadata={"stage": request.stage, "target_ids": list(selected_target_ids)},
            )
        )
        runtime_player.action_history = history

        # Keep the current selections in runtime state so REST, Socket.IO, and
        # post-restart rehydration all expose the same live vote picture.
        current_votes = [
            dict(vote) for vote in runtime_state.day_vote_state.live_votes
            if vote.get("voter_id") != player.id
        ]
        current_votes.append({
            "voter_id": player.id,
            "target_ids": list(selected_target_ids),
            "stage": request.stage.value,
        })
        runtime_state.day_vote_state.live_votes = tuple(current_votes)

        GamePersistence(db).synchronize_state(runtime_state)
        GamePersistence(db).synchronize_player(runtime_state, runtime_player)
        db.commit()
    except DayVoteServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("submit_day_vote", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to submit daytime vote.",
        ) from exc

    await publish_game_state(runtime_state)

    return DayVoteResponseModel(
        vote_id=response.vote_ids[0] if response.vote_ids else None,
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=response.stage,
        voter_id=response.voter_id,
        target_id=response.target_ids[0] if response.target_ids else None,
        target_ids=tuple(response.target_ids),
        submitted_at=response.submitted_at.isoformat(),
        updated=response.updated,
    )


def _mafia_vote_players(runtime_state: RuntimeGameState) -> dict[str, MafiaVotePlayer]:
    return {
        player.player_id: MafiaVotePlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            team=player.team or "",
        )
        for player in runtime_state.players.values()
    }


def _mafia_vote_state_for_round(
    db: Session,
    runtime_state: RuntimeGameState,
    viewer_id: str | None = None,
) -> MafiaVoteStateResponse:
    players = _mafia_vote_players(runtime_state)
    group_members = tuple(
        _public_player_state(player)
        for player in runtime_state.players.values()
        if player.alive and player.in_game and player.team == "GROUP_MAFIA"
    )
    targets = tuple(
        _public_player_state(player)
        for player in runtime_state.players.values()
        if player.alive and player.in_game and player.team != "GROUP_MAFIA"
    )
    primary_votes = (
        db.query(MafiaVote)
        .filter(
            MafiaVote.game_id == runtime_state.game_id,
            MafiaVote.round_number == runtime_state.phase_state.round_number,
            MafiaVote.stage == MafiaVoteStage.PRIMARY,
        )
        .all()
    )
    primary_counts: dict[str, int] = {}
    for vote in primary_votes:
        primary_counts[vote.target_id] = primary_counts.get(vote.target_id, 0) + 1
    highest = max(primary_counts.values()) if primary_counts else 0
    tied_ids = tuple(sorted(target_id for target_id, count in primary_counts.items() if count == highest)) if highest else ()
    stage = MafiaVoteStage.TIE_BREAK if len(tied_ids) > 1 else MafiaVoteStage.PRIMARY
    votes = (
        db.query(MafiaVote)
        .filter(
            MafiaVote.game_id == runtime_state.game_id,
            MafiaVote.round_number == runtime_state.phase_state.round_number,
            MafiaVote.stage == stage,
        )
        .all()
    )
    counts: dict[str, int] = {}
    for vote in votes:
        counts[vote.target_id] = counts.get(vote.target_id, 0) + 1
    own_vote = next((v.target_id for v in votes if v.voter_id == viewer_id), None) if viewer_id else None
    tied = tied_ids if stage == MafiaVoteStage.TIE_BREAK else ()
    return MafiaVoteStateResponse(
        round_number=runtime_state.phase_state.round_number,
        stage=stage,
        group_members=group_members,
        target_players=targets if stage == MafiaVoteStage.PRIMARY else tuple(
            player for player in targets if player.player_id in set(tied)
        ),
        own_vote_target_id=own_vote,
        vote_counts=counts,
        tied_target_ids=tuple(tied),
    )


@router.get(
    "/{room_code}/mafia-vote/state",
    response_model=MafiaVoteStateResponse,
)
def get_mafia_vote_state(
    room_code: str,
    reconnect_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> MafiaVoteStateResponse:
    normalized_room_code = room_code.strip().upper()
    try:
        player_session = PlayerSessionService(db).get_session(reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    player = player_session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    runtime_state = _get_runtime_game_state(db, game)
    runtime_player = runtime_state.players.get(player.id)
    if runtime_player is None or runtime_player.team != "GROUP_MAFIA" or not runtime_player.alive or not runtime_player.in_game:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only living Group Mafia players can access the Mafia vote.")
    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Group Mafia voting is only available during NIGHT.")
    return _mafia_vote_state_for_round(db, runtime_state, player.id)


@router.post(
    "/{room_code}/mafia-vote",
    response_model=MafiaVoteStateResponse,
)
def submit_mafia_vote(
    room_code: str,
    request: MafiaVoteRequest,
    db: Session = Depends(get_db),
) -> MafiaVoteStateResponse:
    normalized_room_code = room_code.strip().upper()
    try:
        player_session = PlayerSessionService(db).get_session(request.reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    player = player_session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    runtime_state = _get_runtime_game_state(db, game)
    actor = runtime_state.players.get(player.id)
    if actor is None or actor.team != "GROUP_MAFIA" or not actor.alive or not actor.in_game:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only living Group Mafia players can submit the Mafia vote.")
    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Group Mafia voting is only available during NIGHT.")
    target = runtime_state.players.get(request.target_id)
    if target is None or not target.alive or not target.in_game or target.team == "GROUP_MAFIA":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Group Mafia can only target a living non-Mafia player.")
    state = _mafia_vote_state_for_round(db, runtime_state, player.id)
    if request.stage != state.stage:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{request.stage.value} voting is not the active Mafia voting stage.",
        )
    if request.stage == MafiaVoteStage.TIE_BREAK and request.target_id not in state.tied_target_ids:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That player is not a current Mafia tie-break candidate.")
    existing = (
        db.query(MafiaVote)
        .filter(
            MafiaVote.game_id == game.id,
            MafiaVote.round_number == runtime_state.phase_state.round_number,
            MafiaVote.stage == request.stage,
            MafiaVote.voter_id == player.id,
        )
        .first()
    )
    if existing is None:
        existing = MafiaVote(
            game_id=game.id,
            round_number=runtime_state.phase_state.round_number,
            stage=request.stage,
            voter_id=player.id,
            target_id=request.target_id,
        )
        db.add(existing)
    else:
        existing.target_id = request.target_id
        existing.modified_at = datetime.now(timezone.utc)
    db.commit()
    return _mafia_vote_state_for_round(db, runtime_state, player.id)


@router.post(
    "/{room_code}/god/mafia-vote/resolve",
    response_model=GodMafiaVoteResolutionResponse,
)
def resolve_mafia_vote(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodMafiaVoteResolutionResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    runtime_state = _get_runtime_game_state(db, game)
    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Group Mafia voting is only available during NIGHT.")
    players = _mafia_vote_players(runtime_state)
    primary_rows = (
        db.query(MafiaVote)
        .filter(
            MafiaVote.game_id == game.id,
            MafiaVote.round_number == runtime_state.phase_state.round_number,
            MafiaVote.stage == MafiaVoteStage.PRIMARY,
        )
        .all()
    )
    if not primary_rows:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No Group Mafia votes have been submitted yet.")
    primary = resolve_group_mafia_kill(
        players=players,
        first_round_votes=(MafiaVoteSubmission(voter_id=v.voter_id, target_id=v.target_id) for v in primary_rows),
    )
    if primary.selected_target_id is not None:
        return GodMafiaVoteResolutionResponse(round_number=runtime_state.phase_state.round_number, stage=MafiaVoteStage.PRIMARY, selected_target_id=primary.selected_target_id, tied_target_ids=(), requires_tie_break=False, reason=primary.reason)
    tie_rows = (
        db.query(MafiaVote)
        .filter(
            MafiaVote.game_id == game.id,
            MafiaVote.round_number == runtime_state.phase_state.round_number,
            MafiaVote.stage == MafiaVoteStage.TIE_BREAK,
        )
        .all()
    )
    if not tie_rows:
        return GodMafiaVoteResolutionResponse(round_number=runtime_state.phase_state.round_number, stage=MafiaVoteStage.TIE_BREAK, selected_target_id=None, tied_target_ids=primary.tied_target_ids, requires_tie_break=True, reason="The Group Mafia vote is tied. A tie-break vote is now required among the tied targets.")
    second = resolve_group_mafia_kill(
        players=players,
        first_round_votes=(MafiaVoteSubmission(voter_id=v.voter_id, target_id=v.target_id) for v in primary_rows),
        second_round_votes=(MafiaVoteSubmission(voter_id=v.voter_id, target_id=v.target_id) for v in tie_rows),
    )
    return GodMafiaVoteResolutionResponse(round_number=runtime_state.phase_state.round_number, stage=MafiaVoteStage.TIE_BREAK, selected_target_id=second.selected_target_id, tied_target_ids=second.second_round.tied_target_ids if second.second_round else (), requires_tie_break=False, reason=second.reason)



def _granny_sacrifice_state(runtime_state: RuntimeGameState, viewer_id: str | None = None) -> GrannySacrificeVoteStateResponse:
    pending = runtime_state.metadata.get("granny_sacrifice_pending")
    if not isinstance(pending, dict):
        return GrannySacrificeVoteStateResponse(
            round_number=runtime_state.phase_state.round_number,
            stage="PRIMARY",
            group_members=(),
            target_players=(),
            pending=False,
            resolved=False,
        )
    eligible_ids = {value for value in pending.get("eligible_ids", []) if isinstance(value, str)}
    group_members = tuple(
        _public_player_state(player)
        for player in runtime_state.players.values()
        if player.player_id in eligible_ids and player.in_game
    )
    votes = dict(pending.get("votes") or {})
    stage = str(pending.get("stage") or "PRIMARY")
    tied_ids = tuple(value for value in pending.get("tied_ids", []) if isinstance(value, str))
    candidate_ids = tied_ids if stage == "TIE_BREAK" else tuple(eligible_ids)
    targets = tuple(
        _public_player_state(player)
        for player in runtime_state.players.values()
        if player.player_id in set(candidate_ids) and player.alive and player.in_game
    )
    counts: dict[str, int] = {}
    for target_id in votes.values():
        if target_id in set(candidate_ids):
            counts[target_id] = counts.get(target_id, 0) + 1
    return GrannySacrificeVoteStateResponse(
        round_number=runtime_state.phase_state.round_number,
        stage=stage,
        group_members=group_members,
        target_players=targets,
        own_vote_target_id=votes.get(viewer_id) if viewer_id else None,
        vote_counts=counts,
        tied_target_ids=tied_ids,
        pending=True,
        resolved=bool(pending.get("resolved")),
        selected_target_id=pending.get("selected_target_id"),
    )


@router.get(
    "/{room_code}/granny-sacrifice/state",
    response_model=GrannySacrificeVoteStateResponse,
)
def get_granny_sacrifice_state(
    room_code: str,
    reconnect_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> GrannySacrificeVoteStateResponse:
    normalized_room_code = room_code.strip().upper()
    try:
        session = PlayerSessionService(db).get_session(reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    player = session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    runtime_state = _get_runtime_game_state(db, game)
    actor = runtime_state.players.get(player.id)
    if actor is None or actor.team != "GROUP_MAFIA" or not actor.alive or not actor.in_game:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only living Group Mafia players can access the sacrifice vote.")
    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Granny sacrifice vote is only available during NIGHT.")
    return _granny_sacrifice_state(runtime_state, player.id)


@router.post(
    "/{room_code}/granny-sacrifice",
    response_model=GrannySacrificeVoteStateResponse,
)
def submit_granny_sacrifice_vote(
    room_code: str,
    request: GrannySacrificeVoteRequest,
    db: Session = Depends(get_db),
) -> GrannySacrificeVoteStateResponse:
    normalized_room_code = room_code.strip().upper()
    try:
        session = PlayerSessionService(db).get_session(request.reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    player = session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    runtime_state = _get_runtime_game_state(db, game)
    actor = runtime_state.players.get(player.id)
    if actor is None or actor.team != "GROUP_MAFIA" or not actor.alive or not actor.in_game:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only living Group Mafia players can submit the sacrifice vote.")
    if runtime_state.phase_state.phase != GamePhase.NIGHT:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Granny sacrifice vote is only available during NIGHT.")
    pending = runtime_state.metadata.get("granny_sacrifice_pending")
    if not isinstance(pending, dict) or pending.get("resolved"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No pending Granny sacrifice vote exists.")
    if request.stage != str(pending.get("stage") or "PRIMARY"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That sacrifice voting stage is no longer active.")
    eligible_ids = {value for value in pending.get("eligible_ids", []) if isinstance(value, str)}
    if request.target_id not in eligible_ids:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The selected player is not eligible for sacrifice.")
    target = runtime_state.players.get(request.target_id)
    if target is None or not target.alive or not target.in_game or target.team != "GROUP_MAFIA":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The selected player is no longer eligible for sacrifice.")
    votes = dict(pending.get("votes") or {})
    votes[actor.player_id] = request.target_id
    pending["votes"] = votes
    runtime_state.metadata["granny_sacrifice_pending"] = pending
    GamePersistence(db).synchronize_state(runtime_state)
    db.commit()
    return _granny_sacrifice_state(runtime_state, actor.player_id)


@router.get(
    "/{room_code}/god/granny-sacrifice/state",
    response_model=GrannySacrificeVoteStateResponse,
)
def get_god_granny_sacrifice_state(
    room_code: str,
    god_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> GrannySacrificeVoteStateResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    try:
        GodAuthorizationService(db).authorize(god_token, game.id)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    runtime_state = _get_runtime_game_state(db, game)
    return _granny_sacrifice_state(runtime_state)


@router.post(
    "/{room_code}/god/granny-sacrifice/resolve",
    response_model=GodGrannySacrificeResolutionResponse,
)
async def resolve_granny_sacrifice(
    room_code: str,
    request: GodTokenRequest,
    db: Session = Depends(get_db),
) -> GodGrannySacrificeResolutionResponse:
    normalized_room_code = room_code.strip().upper()
    game = db.query(Game).filter(Game.room_code == normalized_room_code).first()
    if game is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Game not found.")
    try:
        GodAuthorizationService(db).authorize(request.god_token, game.id)
    except GodAuthorizationServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    runtime_state = _get_runtime_game_state(db, game)
    pending = runtime_state.metadata.get("granny_sacrifice_pending")
    if not isinstance(pending, dict) or pending.get("resolved"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No pending Granny sacrifice vote exists.")
    eligible_ids = {value for value in pending.get("eligible_ids", []) if isinstance(value, str)}
    votes = dict(pending.get("votes") or {})
    votes = {voter: target for voter, target in votes.items() if voter in eligible_ids and target in eligible_ids}
    if not votes:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No Group Mafia sacrifice votes have been submitted yet.")
    counts: dict[str, int] = {}
    for target in votes.values(): counts[target] = counts.get(target, 0) + 1
    highest = max(counts.values())
    tied = tuple(sorted(target for target, count in counts.items() if count == highest))
    stage = str(pending.get("stage") or "PRIMARY")
    if len(tied) > 1 and stage == "PRIMARY":
        pending["stage"] = "TIE_BREAK"
        pending["tied_ids"] = list(tied)
        pending["votes"] = {}
        runtime_state.metadata["granny_sacrifice_pending"] = pending
        GamePersistence(db).synchronize_state(runtime_state)
        db.commit()
        await publish_game_state(runtime_state)
        return GodGrannySacrificeResolutionResponse(
            round_number=runtime_state.phase_state.round_number,
            stage="PRIMARY", selected_target_id=None, tied_target_ids=tied,
            requires_tie_break=True, reason="The Granny sacrifice vote is tied. A tie-break vote is now required.",
        )
    if stage == "TIE_BREAK":
        candidates = set(pending.get("tied_ids") or [])
        if not candidates or not set(votes.values()).issubset(candidates):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tie-break votes must target the tied sacrifice candidates.")
        highest = max(counts.values()); tied = tuple(sorted(target for target, count in counts.items() if count == highest))
        if len(tied) > 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Granny sacrifice tie-break is still tied. Re-vote among the tied players.")
    selected = tied[0]
    from app.services.night_resolution_service import NightResolutionService
    service = NightResolutionService(runtime_state)
    try:
        deaths = service.resolve_granny_sacrifice(selected)
        persistence = GamePersistence(db)
        death_events = [persistence.record_player_killed(state=runtime_state, player_id=death.victim_id, death_info={"cause": death.cause.value, "primary_source_id": death.primary_source_id, "contributing_source_ids": list(death.contributing_source_ids), "successful_kill": death.successful_kill, "prevented": death.prevented, "metadata": death.metadata}, actor_id=death.primary_source_id) for death in deaths]
        persistence.synchronize_state(runtime_state)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await publish_game_events(death_events)
    await publish_game_state(runtime_state)
    return GodGrannySacrificeResolutionResponse(
        round_number=runtime_state.phase_state.round_number,
        stage=stage, selected_target_id=selected, tied_target_ids=(),
        requires_tie_break=False, reason="Granny sacrifice resolved.",
    )

@router.post(
    "/{room_code}/disconnect",
    response_model=DisconnectGameResponse,
)
def disconnect_game(
    room_code: str,
    request: SessionTokenRequest,
    db: Session = Depends(get_db),
) -> DisconnectGameResponse:
    normalized_room_code = room_code.strip().upper()

    service = PlayerSessionService(db)

    try:
        player_session = service.get_session(
            request.reconnect_token,
        )
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        player_session = service.disconnect(
            request.reconnect_token,
        )
        db.commit()
    except PlayerSessionServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
        runtime_player = runtime_state.players.get(player.id)
        if runtime_player is None:
            raise RuntimeError("Runtime player state is unavailable.")
        runtime_player.connection_state = player.connection_state
    except Exception as exc:
        _log_api_exception("disconnect_game", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to synchronize runtime player state.",
        ) from exc

    return DisconnectGameResponse(
        game_id=game.id,
        room_code=game.room_code,
        player_id=player.id,
        session_id=player_session.id,
        display_name=player.display_name,
        seat=player.seat,
        connected=player_session.connected,
        game_status=game.status.value,
    )


@router.post(
    "/{room_code}/reconnect",
    response_model=ReconnectGameResponse,
)
def reconnect_game(
    room_code: str,
    request: SessionTokenRequest,
    db: Session = Depends(get_db),
) -> ReconnectGameResponse:
    normalized_room_code = room_code.strip().upper()

    service = PlayerSessionService(db)

    try:
        player_session = service.get_session(
            request.reconnect_token,
        )
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        response = service.reconnect(
            request.reconnect_token,
        )
        db.commit()
    except PlayerSessionServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    try:
        runtime_state = _get_runtime_game_state(db, game)
        runtime_player = runtime_state.players.get(response.player_id)
        if runtime_player is None:
            raise RuntimeError("Runtime player state is unavailable.")
        runtime_player.connection_state = player.connection_state
    except Exception as exc:
        _log_api_exception("reconnect_game", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to synchronize runtime player state.",
        ) from exc

    return ReconnectGameResponse(
        game_id=response.game_id,
        room_code=response.room_code,
        player_id=response.player_id,
        session_id=response.session_id,
        display_name=response.display_name,
        seat=response.seat,
        status=response.game_status,
    )

@router.post(
    "/{room_code}/leave",
    response_model=LeaveGameResponse,
)
async def leave_game(
    room_code: str,
    request: SessionTokenRequest,
    db: Session = Depends(get_db),
) -> LeaveGameResponse:
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)

    try:
        player_session = session_service.get_session(
            request.reconnect_token,
        )
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    service = PlayerLifecycleService(db)

    try:
        response = service.leave_player(
            state=_get_runtime_game_state(db, game),
            player_id=player.id,
        )
        db.commit()
    except PlayerLifecycleServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("leave_game", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to remove player from game.",
        ) from exc

    event = (
        db.query(GameEvent)
        .filter(
            GameEvent.game_id == game.id,
            GameEvent.event_type == PLAYER_LEFT,
            GameEvent.target_id == response.player_id,
        )
        .order_by(GameEvent.created_at.desc())
        .first()
    )

    if event is not None:
        try:
            await publish_game_event(event)
        except Exception as exc:
            # Realtime delivery is best-effort; the durable leave event is already committed.
            _log_api_exception("leave_game.publish_event", exc, game_id=str(game.id), room_code=game.room_code)

    return LeaveGameResponse(
        game_id=response.game_id,
        room_code=game.room_code,
        player_id=response.player_id,
        display_name=response.display_name,
        seat=response.seat,
        in_game=response.in_game,
        alive=response.alive,
        left_at=response.left_at.isoformat(),
    )


@router.post(
    "/{room_code}/action",
    response_model=PlayerActionResponse,
)
async def submit_player_action(
    room_code: str,
    request: PlayerActionRequest,
    db: Session = Depends(get_db),
) -> PlayerActionResponse:
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)

    try:
        player_session = session_service.get_session(request.reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game

    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
    except Exception as exc:
        _log_api_exception("submit_player_action", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    if runtime_state.phase_state.phase not in {
        GamePhase.DAY,
        GamePhase.NIGHT,
        GamePhase.MORNING,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Player actions are not available during "
                f"phase '{runtime_state.phase_state.phase.value}'."
            ),
        )

    if runtime_state.phase_state.phase == GamePhase.NIGHT:
        already_resolved = (
            db.query(GameEvent)
            .filter(
                GameEvent.game_id == game.id,
                GameEvent.event_type == NIGHT_RESOLVED_EVENT,
                GameEvent.round_number
                == runtime_state.phase_state.round_number,
            )
            .first()
        )
        if already_resolved is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Night has already been resolved for this round.",
            )

    if (
        request.action_kind == ActionKind.NIGHT_POWER
        and runtime_state.phase_state.phase == GamePhase.MORNING
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Night powers can only be submitted during the night phase.",
        )

    try:
        role_configuration = load_role_configuration()
    except Exception as exc:
        _log_api_exception("submit_player_action", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Game configuration is invalid or unavailable.",
        ) from exc

    intent = ActionIntent(
        actor_id=player.id,
        action_kind=request.action_kind,
        power_id=request.power_id,
        target_ids=tuple(request.target_ids),
        metadata=request.metadata,
    )

    previous_event_ids = _event_ids_for_game(db, game.id)

    try:
        power_configuration = load_power_configuration()
    except Exception as exc:
        _log_api_exception("submit_player_action", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Game power configuration is invalid or unavailable.",
        ) from exc

    service = GameService(
        session=db,
        role_config=role_configuration,
        power_config=power_configuration,
    )

    runtime_snapshot = snapshot_runtime_state(runtime_state)

    try:
        response = service.submit_action(
            state=runtime_state,
            intent=intent,
            role_config=role_configuration,
        )

        if response.action_id is not None:
            persisted_action = db.get(GameAction, response.action_id)
            if persisted_action is not None:
                persisted_result = dict(persisted_action.result or {})
                persisted_result["round_number"] = runtime_state.phase_state.round_number
                persisted_result["effects"] = [
                    {
                        "effect_type": effect.effect_type,
                        "actor_id": effect.actor_id,
                        "target_ids": list(effect.target_ids),
                        "data": effect.data,
                    }
                    for effect in response.effects
                ]
                persisted_action.result = persisted_result

        db.commit()
    except GameServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        restore_runtime_state(runtime_state, runtime_snapshot)
        logger.exception(
            "Player action failed",
            extra={
                "game_id": str(game.id),
                "room_code": game.room_code,
                "player_id": str(player.id),
                "round_number": runtime_state.phase_state.round_number,
                "phase": runtime_state.phase_state.phase.value,
                "action_kind": request.action_kind.value,
                "power_id": request.power_id,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to submit player action.",
        ) from exc

    await publish_game_events(
        _new_events_for_game(db, game.id, previous_event_ids)
    )

    result = response.result

    if result.outcome == ResolutionOutcome.INVALID:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=result.message or "Action validation failed.",
        )

    return PlayerActionResponse(
        action_id=response.action_id,
        game_id=game.id,
        room_code=game.room_code,
        round_number=runtime_state.phase_state.round_number,
        phase=runtime_state.phase_state.phase.value,
        outcome=result.outcome.value,
        actor_id=result.actor_id,
        action_kind=result.action_kind,
        power_id=result.power_id,
        target_ids=result.target_ids,
        successful_targets=result.successful_targets,
        blocked_targets=result.blocked_targets,
        message=result.message,
    )



@router.post(
    "/{room_code}/statement",
    response_model=StatementResponseModel,
)
async def submit_statement(
    room_code: str,
    request: StatementRequest,
    db: Session = Depends(get_db),
) -> StatementResponseModel:
    normalized_room_code = room_code.strip().upper()

    session_service = PlayerSessionService(db)
    try:
        player_session = session_service.get_session(request.reconnect_token)
    except PlayerSessionServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    player = player_session.game_player
    game = player.game
    if game.room_code != normalized_room_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Game not found.",
        )

    try:
        runtime_state = _get_runtime_game_state(db, game)
        response = StatementService(db).submit_statement(
            runtime_state,
            player_id=player.id,
            statement=request.statement,
        )
        GamePersistence(db).synchronize_state(runtime_state)
        db.commit()
    except StatementServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        _log_api_exception("submit_statement", exc)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to submit statement.",
        ) from exc

    await publish_game_state(runtime_state)

    return StatementResponseModel(
        game_id=game.id,
        room_code=game.room_code,
        round_number=response.round_number,
        player_id=response.player_id,
        word_count=response.word_count,
        forced_role_reveal=response.forced_role_reveal,
        revealed_role=response.revealed_role,
        message=response.message,
    )
