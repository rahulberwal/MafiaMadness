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
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.types import ActionIntent, ResolutionResult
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
from app.models.vote import VoteStage
from app.runtime import runtime_game_registry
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
from app.services.game_service import GameService, GameServiceError
from app.services.day_vote_application_service import (
    DayVoteApplicationService,
    DayVoteApplicationServiceError,
)
from app.services.game_persistence import GamePersistence
from app.services.night_resolution_service import (
    NightResolutionService,
    NightResolutionServiceError,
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
    death_info: dict | None
    connection_state: str


class PlayerGameStateResponse(BaseModel):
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


class JoinGameRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=64)


class JoinGameResponse(BaseModel):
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


class DayVoteRequest(BaseModel):
    reconnect_token: str = Field(min_length=1)
    stage: VoteStage
    target_id: str = Field(min_length=1)


class DayVoteResponseModel(BaseModel):
    vote_id: str | None
    game_id: str
    room_code: str
    round_number: int
    stage: VoteStage
    voter_id: str
    target_id: str
    submitted_at: str
    updated: bool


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
    occupied_seats = {
        player.seat
        for player in game.players
        if player.in_game
    }

    for seat in range(1, game.max_players + 1):
        if seat not in occupied_seats:
            return seat

    return None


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
        death_info=player.death_info,
        connection_state=player.connection_state,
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


def _private_player_state(
    player: RuntimePlayerState,
) -> PrivatePlayerStateResponse:
    return PrivatePlayerStateResponse(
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
        death_info=player.death_info,
        connection_state=player.connection_state,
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


@router.get(
    "/{room_code}/state",
    response_model=PlayerGameStateResponse,
)
def get_player_game_state(
    room_code: str,
    reconnect_token: str = Query(min_length=1),
    db: Session = Depends(get_db),
) -> PlayerGameStateResponse:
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

    if not player.in_game:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Player is no longer in the game.",
        )

    try:
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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

    public_players = tuple(
        _public_player_state(runtime_player)
        for runtime_player in runtime_state.players.values()
        if runtime_player.in_game
    )

    return PlayerGameStateResponse(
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
        me=_private_player_state(runtime_player),
    )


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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    players = tuple(
        _private_player_state(runtime_player)
        for runtime_player in runtime_state.players.values()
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

    if game.status != GameStatus.LOBBY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Game is no longer accepting new players.",
        )

    active_players = [
        player
        for player in game.players
        if player.in_game
    ]

    if len(active_players) >= game.max_players:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Game is full.",
        )

    normalized_display_name = display_name.casefold()

    if any(
        player.display_name.casefold() == normalized_display_name
        for player in active_players
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Display name is already in use in this game.",
        )

    seat = _get_next_available_seat(game)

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
        alive=True,
        in_game=True,
        connection_state="CONNECTED",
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
        runtime_state = runtime_game_registry.get(game.id)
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
        runtime_state = runtime_game_registry.get(game.id)
        runtime_state.players[player.id] = _create_runtime_player_state(
            player,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to initialize runtime player state.",
        ) from exc

    try:
        await publish_game_event(event)
    except Exception:
        # Realtime delivery is best-effort; the durable join event is already committed.
        pass

    return JoinGameResponse(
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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

    # GameAction is the durable source of submitted/resolved actions.
    # GameEvent is an audit/broadcast record and must not be required to carry
    # the correct round metadata for night resolution to work.
    actions = (
        db.query(GameAction)
        .filter(
            GameAction.game_id == game.id,
            GameAction.status.in_(
                [ActionStatus.RESOLVED, ActionStatus.NO_EFFECT]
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

    resolutions: list[ActionResolution] = []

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

        try:
            result = ResolutionResult(
                outcome=ResolutionOutcome(result_data["outcome"]),
                actor_id=result_data["actor_id"],
                action_kind=ActionKind(result_data["action_kind"]),
                power_id=result_data.get("power_id"),
                target_ids=tuple(result_data.get("target_ids", ())),
                successful_targets=tuple(
                    result_data.get("successful_targets", ())
                ),
                blocked_targets=tuple(
                    result_data.get("blocked_targets", ())
                ),
                message=result_data.get("message"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Persisted action resolution data is invalid.",
            ) from exc

        effects = tuple(
            ResolutionEffect(
                effect_type=effect_data["effect_type"],
                actor_id=effect_data["actor_id"],
                target_ids=tuple(effect_data.get("target_ids", ())),
                data=effect_data.get("data"),
            )
            for effect_data in result_data.get("effects", ())
            if isinstance(effect_data, dict)
        )

        resolutions.append(
            ActionResolution(
                result=result,
                effects=effects,
                updated_player_states=None,
            )
        )

    service = NightResolutionService(runtime_state)

    try:
        response = service.resolve(tuple(resolutions))
        persistence = GamePersistence(db)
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
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve night.",
        ) from exc

    await publish_game_events(persisted_death_events)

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
        runtime_state = runtime_game_registry.get(game.id)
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
        runtime_state = runtime_game_registry.get(game.id)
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
        runtime_state = runtime_game_registry.get(game.id)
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
        runtime_state = runtime_game_registry.get(game.id)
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = GameApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_morning()
        db.commit()
    except GameApplicationServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start morning.",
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve victory check.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        # Realtime delivery is best-effort; the durable action/event is already committed.
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_top_group()
        GamePersistence(db).record_vote_started(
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
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Top Group voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.resolve_top_group()
        result = response.result
        GamePersistence(db).record_vote_resolved(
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Top Group voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_final()
        GamePersistence(db).record_vote_started(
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Final voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.resolve_final()
        result = response.result
        GamePersistence(db).record_vote_resolved(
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Final voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.start_tie_break()
        GamePersistence(db).record_vote_started(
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to start Tie-Break voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    previous_event_ids = _event_ids_for_game(db, game.id)

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        response = service.resolve_tie_break()
        result = response.result
        GamePersistence(db).record_vote_resolved(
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to resolve Tie-Break voting.",
        ) from exc

    try:
        await publish_game_events(
            _new_events_for_game(db, game.id, previous_event_ids)
        )
    except Exception:
        pass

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
    "/{room_code}/god/day-vote/complete",
    response_model=GodDayVoteCompletionResponse,
)
def complete_day_vote(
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    service = DayVoteApplicationService(
        session=db,
        state=runtime_state,
    )

    try:
        if request.stage == VoteStage.FINAL:
            result_response = service.resolve_final()

            if result_response.result.requires_tie_break:
                db.commit()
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
        transition = game_service.start_night()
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
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to complete daytime voting.",
        ) from exc

    return GodDayVoteCompletionResponse(
        game_id=completion.game_id,
        room_code=game.room_code,
        round_number=completion.round_number,
        stage=completion.stage.value,
        elimination_ids=completion.elimination.elimination_ids,
        status=game.status.value,
        phase=transition.transition.new_phase.value,
    )


@router.post(
    "/{room_code}/vote",
    response_model=DayVoteResponseModel,
)
def submit_day_vote(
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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Runtime game state is unavailable.",
        ) from exc

    if runtime_state.phase_state.phase != GamePhase.DAY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Daytime voting is only available during the day phase.",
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

    service = DayVoteService(db)

    try:
        response = service.submit_vote(
            game_id=game.id,
            round_number=runtime_state.phase_state.round_number,
            stage=request.stage,
            voter_id=player.id,
            target_id=request.target_id,
        )
        db.commit()
    except DayVoteServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to submit daytime vote.",
        ) from exc

    return DayVoteResponseModel(
        vote_id=response.vote_id,
        game_id=response.game_id,
        room_code=game.room_code,
        round_number=response.round_number,
        stage=response.stage,
        voter_id=response.voter_id,
        target_id=response.target_id,
        submitted_at=response.submitted_at.isoformat(),
        updated=response.updated,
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
        runtime_state = runtime_game_registry.get(game.id)
        runtime_player = runtime_state.players.get(player.id)
        if runtime_player is None:
            raise RuntimeError("Runtime player state is unavailable.")
        runtime_player.connection_state = player.connection_state
    except Exception as exc:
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
        runtime_state = runtime_game_registry.get(response.game_id)
        runtime_player = runtime_state.players.get(response.player_id)
        if runtime_player is None:
            raise RuntimeError("Runtime player state is unavailable.")
        runtime_player.connection_state = player.connection_state
    except Exception as exc:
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
            state=runtime_game_registry.get(game.id),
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
        except Exception:
            # Realtime delivery is best-effort; the durable leave event is already committed.
            pass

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
        runtime_state = runtime_game_registry.get(game.id)
    except Exception as exc:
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

    try:
        role_configuration = load_role_configuration()
    except Exception as exc:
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

    service = GameService(
        session=db,
        role_config=role_configuration,
    )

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
