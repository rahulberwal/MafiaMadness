from dataclasses import dataclass, field
from typing import Any

from app.engine.phase_transition import GamePhase, PhaseState


@dataclass
class DayVoteState:
    """Runtime state for the active daytime voting sequence."""

    round_number: int | None = None
    active_stage: str | None = None
    top_group_ids: tuple[str, ...] = ()
    final_candidate_ids: tuple[str, ...] = ()
    tie_break_candidate_ids: tuple[str, ...] = ()
    lawyer_protected_id: str | None = None
    pollster_selected_ids: tuple[str, ...] | None = None
    survivor_id: str | None = None
    survivor_replacement_used: bool = False
    live_votes: tuple[dict[str, object], ...] = ()



class GameStateError(Exception):
    """Raised when runtime game state is invalid."""


@dataclass
class RuntimePlayerState:
    """
    Runtime state for one player.

    Original role/alignment are immutable historical identity fields.
    Current role/alignment/team represent the player's current state.
    """

    player_id: str
    display_name: str
    seat: int

    alive: bool = True
    in_game: bool = True

    original_role: str | None = None
    current_role: str | None = None

    original_alignment: str | None = None
    current_alignment: str | None = None

    team: str | None = None

    statuses: list | dict | None = None
    powers: dict | None = None
    role_history: list | None = None
    action_history: list | None = None
    death_info: dict | None = None

    connection_state: str = "CONNECTED"
    participant_type: str = "PLAYER"

    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RuntimeGameState:
    """
    Complete in-memory runtime state for one active game.

    This is deliberately independent of SQLAlchemy models.
    Persistence and event recording belong to the application layer.
    """

    game_id: str
    room_code: str

    phase_state: PhaseState

    mode: str
    ruleset_version: str
    role_config_version: str
    mode_version: str

    max_players: int = 40

    starting_core_players: int | None = None

    players: dict[str, RuntimePlayerState] = field(default_factory=dict)

    day_vote_state: DayVoteState = field(default_factory=DayVoteState)

    god_player_id: str | None = None

    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> GamePhase:
        """Expose the current game phase as a status-compatible accessor."""
        return self.phase_state.phase


def validate_runtime_player(
    player: RuntimePlayerState,
) -> None:
    """Validate the basic structure of one runtime player."""

    if not player.player_id:
        raise GameStateError(
            "Runtime player must contain a player ID."
        )

    if not player.display_name:
        raise GameStateError(
            "Runtime player must contain a display name."
        )

    if player.seat < 0:
        raise GameStateError(
            "Player seat cannot be negative."
        )

    if player.alive and not player.in_game:
        raise GameStateError(
            "A player cannot remain alive after leaving the game."
        )


def validate_runtime_game_state(
    state: RuntimeGameState,
) -> None:
    """Validate the basic structure of the complete runtime game state."""

    if not state.game_id:
        raise GameStateError(
            "Runtime game state must contain a game ID."
        )

    if not state.room_code:
        raise GameStateError(
            "Runtime game state must contain a room code."
        )

    if state.max_players <= 0:
        raise GameStateError(
            "Maximum player count must be greater than zero."
        )

    if len(state.players) > state.max_players:
        raise GameStateError(
            "Runtime player count exceeds the game maximum."
        )

    if state.starting_core_players is not None:
        if state.starting_core_players <= 0:
            raise GameStateError(
                "Starting core player count must be positive."
            )

    if state.god_player_id is not None:
        if state.god_player_id not in state.players:
            raise GameStateError(
                "God player ID does not reference a runtime player."
            )

    seats: set[int] = set()

    for player_id, player in state.players.items():
        if player_id != player.player_id:
            raise GameStateError(
                "Runtime player dictionary key does not match "
                "the player's ID."
            )

        validate_runtime_player(player)

        if player.seat in seats:
            raise GameStateError(
                f"Duplicate player seat: {player.seat}."
            )

        seats.add(player.seat)


def get_living_players(
    state: RuntimeGameState,
) -> tuple[RuntimePlayerState, ...]:
    """Return players who are alive and still in the game."""

    validate_runtime_game_state(state)

    return tuple(
        player
        for player in state.players.values()
        if player.alive and player.in_game
    )


def get_living_core_players(
    state: RuntimeGameState,
) -> tuple[RuntimePlayerState, ...]:
    """
    Return living Mafia and Villager players.

    Neutrals are intentionally excluded.
    """

    validate_runtime_game_state(state)

    return tuple(
        player
        for player in state.players.values()
        if (
            player.alive
            and player.in_game
            and player.current_alignment in {
                "MAFIA",
                "VILLAGER",
            }
        )
    )


def add_player(
    state: RuntimeGameState,
    player: RuntimePlayerState,
) -> None:
    """
    Add one player to runtime state.

    Player IDs and seats must both be unique.
    """

    validate_runtime_game_state(state)
    validate_runtime_player(player)

    if player.player_id in state.players:
        raise GameStateError(
            f"Player '{player.player_id}' already exists."
        )

    if len(state.players) >= state.max_players:
        raise GameStateError(
            "Cannot add player: game has reached its maximum player count."
        )

    if any(
        existing.seat == player.seat
        for existing in state.players.values()
    ):
        raise GameStateError(
            f"Seat {player.seat} is already occupied."
        )

    state.players[player.player_id] = player


def mark_player_left(
    state: RuntimeGameState,
    player_id: str,
) -> None:
    """
    Remove a player logically from the active game.

    Leaving is not treated as death.

    The player record remains in runtime state so historical actions,
    votes, and events can continue to reference the same identity.
    """

    validate_runtime_game_state(state)

    player = state.players.get(player_id)

    if player is None:
        raise GameStateError(
            f"Unknown player: '{player_id}'."
        )

    if not player.in_game:
        raise GameStateError(
            f"Player '{player_id}' has already left the game."
        )

    player.in_game = False
    player.alive = False


def mark_player_dead(
    state: RuntimeGameState,
    player_id: str,
    death_info: dict[str, Any],
) -> None:
    """
    Mark an in-game player dead.

    Death does not remove the player from the game.
    """

    validate_runtime_game_state(state)

    player = state.players.get(player_id)

    if player is None:
        raise GameStateError(
            f"Unknown player: '{player_id}'."
        )

    if not player.in_game:
        raise GameStateError(
            f"Player '{player_id}' is not currently in the game."
        )

    if not player.alive:
        raise GameStateError(
            f"Player '{player_id}' is already dead."
        )

    player.alive = False
    player.death_info = dict(death_info)


def mark_player_resurrected(
    state: RuntimeGameState,
    player_id: str,
) -> None:
    """Mark a previously dead player alive again."""

    validate_runtime_game_state(state)

    player = state.players.get(player_id)

    if player is None:
        raise GameStateError(
            f"Unknown player: '{player_id}'."
        )

    if not player.in_game:
        raise GameStateError(
            f"Player '{player_id}' cannot be resurrected after leaving the game."
        )

    if player.alive:
        raise GameStateError(
            f"Player '{player_id}' is already alive."
        )

    player.alive = True
    player.death_info = None


def record_round_deaths(
    state: RuntimeGameState,
    *,
    round_number: int,
    deaths: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> None:
    """Record immutable round-scoped death snapshots for public morning mechanics."""
    if not isinstance(deaths, (list, tuple)):
        raise GameStateError("Round deaths must be supplied as a list or tuple.")

    round_deaths = state.metadata.setdefault("round_deaths", {})
    if not isinstance(round_deaths, dict):
        raise GameStateError("Runtime round-death metadata is invalid.")

    key = str(round_number)
    existing = round_deaths.setdefault(key, [])
    if not isinstance(existing, list):
        raise GameStateError("Runtime round-death list is invalid.")

    for death in deaths:
        if not isinstance(death, dict):
            raise GameStateError("Round-death entries must be dictionaries.")
        existing.append(dict(death))


def set_phase_state(
    state: RuntimeGameState,
    phase_state: PhaseState,
) -> None:
    """Replace the current runtime phase state."""

    if not isinstance(phase_state, PhaseState):
        raise GameStateError(
            "Invalid phase state."
        )

    state.phase_state = phase_state


def set_starting_core_players(
    state: RuntimeGameState,
    starting_core_players: int,
) -> None:
    """Set the immutable starting Mafia/Villager core size."""

    if starting_core_players <= 0:
        raise GameStateError(
            "Starting core player count must be positive."
        )

    if state.starting_core_players is not None:
        raise GameStateError(
            "Starting core player count has already been set."
        )

    state.starting_core_players = starting_core_players


def get_player(
    state: RuntimeGameState,
    player_id: str,
) -> RuntimePlayerState:
    """Return one runtime player by ID."""

    validate_runtime_game_state(state)

    player = state.players.get(player_id)

    if player is None:
        raise GameStateError(
            f"Unknown player: '{player_id}'."
        )

    return player


class GameStateManager:
    """Facade for safe runtime game-state operations."""

    def validate(
        self,
        state: RuntimeGameState,
    ) -> None:
        """Validate the complete runtime state."""

        validate_runtime_game_state(state)

    def get_player(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> RuntimePlayerState:
        """Return one runtime player."""

        return get_player(
            state=state,
            player_id=player_id,
        )

    def add_player(
        self,
        state: RuntimeGameState,
        player: RuntimePlayerState,
    ) -> None:
        """Add one runtime player."""

        add_player(
            state=state,
            player=player,
        )

    def mark_player_left(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> None:
        """Logically remove one player from the active game."""

        mark_player_left(
            state=state,
            player_id=player_id,
        )

    def mark_player_dead(
        self,
        state: RuntimeGameState,
        player_id: str,
        death_info: dict[str, Any],
    ) -> None:
        """Mark one player dead."""

        mark_player_dead(
            state=state,
            player_id=player_id,
            death_info=death_info,
        )

    def mark_player_resurrected(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> None:
        """Resurrect one in-game player."""

        mark_player_resurrected(
            state=state,
            player_id=player_id,
        )

    def set_phase_state(
        self,
        state: RuntimeGameState,
        phase_state: PhaseState,
    ) -> None:
        """Set the current phase state."""

        set_phase_state(
            state=state,
            phase_state=phase_state,
        )