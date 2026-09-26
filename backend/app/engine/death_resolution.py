from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from app.engine.death_queue import (
    DeathQueue,
    DeathQueueResult,
    FinalizedDeath,
)
from app.engine.death_triggers import (
    DeathTriggerContext,
    DeathTriggerRegistry,
    build_default_registry,
)
from app.engine.enums import DeathCause
from app.engine.types import DeathEvent


class DeathResolutionError(Exception):
    """Raised when death resolution encounters invalid state."""


@dataclass
class DeathResolutionPlayer:
    """
    Minimal mutable player state required by death resolution.

    This is intentionally independent from SQLAlchemy. Database
    persistence will be added at the engine/application boundary.
    """

    player_id: str
    alive: bool
    in_game: bool
    seat: int | None = None
    current_role: str | None = None
    original_role: str | None = None
    current_alignment: str | None = None
    team: str | None = None
    statuses: dict[str, Any] = field(default_factory=dict)
    powers: dict[str, dict[str, Any]] = field(default_factory=dict)
    role_history: list[dict[str, Any]] = field(default_factory=list)
    action_history: list[dict[str, Any]] = field(default_factory=list)
    death_info: dict[str, Any] | None = None


@dataclass(frozen=True)
class DeathResolutionEffect:
    """
    Declarative effect produced while resolving a finalized death.

    Later systems can consume these effects to implement specific
    mechanics such as Granny, BOOM, Converter, Corruptor, Jester,
    Bodyguard, LuckyGuard, and Crusader.
    """

    effect_type: str
    source_id: str | None = None
    target_ids: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DeathResolutionResult:
    """Complete result of one death-resolution pass."""

    finalized_deaths: tuple[FinalizedDeath, ...]
    effects: tuple[DeathResolutionEffect, ...]
    updated_players: dict[str, DeathResolutionPlayer]


def _copy_players(
    players: dict[str, DeathResolutionPlayer],
) -> dict[str, DeathResolutionPlayer]:
    """Create an independent copy of player runtime state."""

    return deepcopy(players)


def _validate_players(
    players: dict[str, DeathResolutionPlayer],
) -> None:
    """Validate basic player-state invariants."""

    if not isinstance(players, dict):
        raise DeathResolutionError(
            "Players must be supplied as a dictionary."
        )

    for player_id, player in players.items():
        if not player_id:
            raise DeathResolutionError(
                "Player IDs cannot be empty."
            )

        if player.player_id != player_id:
            raise DeathResolutionError(
                f"Player dictionary key '{player_id}' does not match "
                f"player ID '{player.player_id}'."
            )

        if not isinstance(player.alive, bool):
            raise DeathResolutionError(
                f"Player '{player_id}' has invalid alive state."
            )

        if not isinstance(player.in_game, bool):
            raise DeathResolutionError(
                f"Player '{player_id}' has invalid in_game state."
            )


def _mark_player_dead(
    player: DeathResolutionPlayer,
    death: FinalizedDeath,
) -> None:
    """
    Apply the final death state to one player.

    This only changes the player's core death state. Role-specific
    consequences are handled separately.
    """

    player.alive = False

    player.death_info = {
        "cause": death.cause.value,
        "primary_source_id": death.primary_source_id,
        "contributing_source_ids": list(
            death.contributing_source_ids
        ),
        "successful_kill": death.successful_kill,
        "prevented": death.prevented,
        "metadata": deepcopy(death.metadata),
    }


def _default_death_effects(
    death: FinalizedDeath,
    players: dict[str, DeathResolutionPlayer],
) -> tuple[DeathResolutionEffect, ...]:
    """
    Produce the generic death effect.

    Role-specific handlers are registered separately.
    """

    if death.victim_id not in players:
        raise DeathResolutionError(
            f"Finalized death references unknown player "
            f"'{death.victim_id}'."
        )

    return (
        DeathResolutionEffect(
            effect_type="PLAYER_DIED",
            source_id=death.primary_source_id,
            target_ids=(death.victim_id,),
            data={
                "cause": death.cause.value,
                "contributing_source_ids": list(
                    death.contributing_source_ids
                ),
            },
        ),
    )


def _convert_trigger_effect(
    effect: dict[str, Any],
) -> DeathResolutionEffect:
    """
    Convert a declarative death-trigger effect into the common
    death-resolution effect representation.
    """

    if not isinstance(effect, dict):
        raise DeathResolutionError(
            "Death-trigger effects must be dictionaries."
        )

    effect_type = effect.get("effect_type")

    if not effect_type:
        raise DeathResolutionError(
            "Death-trigger effect is missing effect_type."
        )

    source_id = effect.get("source_id")
    target_ids = effect.get("target_ids", ())
    data = effect.get("data", {})

    if target_ids is None:
        target_ids = ()

    if not isinstance(target_ids, (tuple, list)):
        raise DeathResolutionError(
            "Death-trigger effect target_ids must be a tuple or list."
        )

    if not isinstance(data, dict):
        raise DeathResolutionError(
            "Death-trigger effect data must be a dictionary."
        )

    return DeathResolutionEffect(
        effect_type=effect_type,
        source_id=source_id,
        target_ids=tuple(target_ids),
        data=deepcopy(data),
    )


class DeathResolver:
    """
    Central death-resolution coordinator.

    Responsibilities:

    1. Process the death queue.
    2. Mark finalized victims dead.
    3. Generate generic death effects.
    4. Invoke the DeathTriggerRegistry.
    5. Allow trigger handlers to enqueue additional deaths.
    6. Continue until the death queue is empty.

    This class deliberately does NOT contain individual role rules.
    """

    def __init__(
        self,
        trigger_registry: DeathTriggerRegistry | None = None,
    ) -> None:
        """
        Create a death resolver.

        If no registry is supplied, the default death-trigger registry
        is created automatically.
        """

        self._trigger_registry = (
            trigger_registry
            if trigger_registry is not None
            else build_default_registry()
        )

    @property
    def trigger_registry(self) -> DeathTriggerRegistry:
        """Return the registry used by this resolver."""

        return self._trigger_registry

    def register_trigger_handler(self, handler) -> None:
        """
        Register a death-trigger handler in the resolver's registry.

        This compatibility method keeps the resolver convenient for
        callers while ensuring there is only one trigger system.
        """

        self._trigger_registry.register(handler)

    def clear_trigger_handlers(self) -> None:
        """Remove all death-trigger handlers from the registry."""

        self._trigger_registry.clear()

    def _run_trigger_handlers(
        self,
        death: FinalizedDeath,
        players: dict[str, DeathResolutionPlayer],
        queue: DeathQueue,
        converter_choices: dict[str, str],
    ) -> tuple[DeathResolutionEffect, ...]:
        """
        Run the centralized death-trigger registry.

        Trigger handlers receive the mutable working player state and
        the same death queue being resolved, allowing them to enqueue
        dependent deaths.
        """

        context = DeathTriggerContext(
            players=players,
            death_queue=queue,
            converter_choices=converter_choices,
        )

        results = self._trigger_registry.run(
            death=death,
            context=context,
        )

        effects: list[DeathResolutionEffect] = []

        for result in results:
            for effect in result.effects:
                effects.append(
                    _convert_trigger_effect(effect)
                )

        return tuple(effects)

    def resolve(
        self,
        queue: DeathQueue,
        players: dict[str, DeathResolutionPlayer],
        converter_choices: dict[str, str] | None = None,
    ) -> DeathResolutionResult:
        """
        Resolve all currently pending deaths.

        The original player dictionary is never mutated.

        Converter choices must be supplied through `converter_choices`
        when a qualifying Converter death is present. The Converter
        trigger validates that the selected target is eligible.

        Registered trigger handlers may add new death events to the
        queue. Those events are processed before resolution completes.

        `converter_choices` is supplied by the trusted server-side
        application layer after the Converter has selected an eligible
        Villager. The death trigger never chooses a Converter target
        automatically.
        """

        _validate_players(players)

        if converter_choices is None:
            converter_choices = {}

        if not isinstance(converter_choices, dict):
            raise DeathResolutionError(
                "converter_choices must be a dictionary."
            )

        for converter_id, target_id in converter_choices.items():
            if not isinstance(converter_id, str) or not converter_id:
                raise DeathResolutionError(
                    "Converter choice keys must be non-empty strings."
                )

            if not isinstance(target_id, str) or not target_id:
                raise DeathResolutionError(
                    "Converter choice targets must be non-empty strings."
                )

        converter_choices = dict(converter_choices)

        updated_players = _copy_players(players)
        effects: list[DeathResolutionEffect] = []

        processed_deaths: set[str] = set()

        while queue.has_pending():
            death = queue.process_next()

            if death is None:
                continue

            victim_id = death.victim_id

            if victim_id not in updated_players:
                raise DeathResolutionError(
                    f"Finalized death references unknown player "
                    f"'{victim_id}'."
                )

            player = updated_players[victim_id]

            # A player should only transition from alive to dead once.
            # Duplicate killer events are merged by DeathQueue.
            if victim_id not in processed_deaths:
                _mark_player_dead(
                    player=player,
                    death=death,
                )

                processed_deaths.add(victim_id)

                effects.extend(
                    _default_death_effects(
                        death=death,
                        players=updated_players,
                    )
                )

                effects.extend(
                    self._run_trigger_handlers(
                        death=death,
                        players=updated_players,
                        queue=queue,
                        converter_choices=converter_choices,
                    )
                )

                # Some role triggers (Jester/Rogue) can survive a death
                # attempt and transform instead. Such a trigger explicitly
                # restores the victim before the queue continues.
                if player.alive:
                    updated_players[victim_id].death_info = None
                    processed_deaths.discard(victim_id)
                    queue.state.finalized = [
                        finalized
                        for finalized in queue.state.finalized
                        if finalized.victim_id != victim_id
                    ]
                    queue.state.finalized_victims.discard(victim_id)

        queue_result: DeathQueueResult = DeathQueueResult(
            finalized_deaths=tuple(queue.state.finalized),
            remaining_queue_size=queue.pending_count(),
        )

        return DeathResolutionResult(
            finalized_deaths=queue_result.finalized_deaths,
            effects=tuple(effects),
            updated_players=updated_players,
        )


def create_night_kill_event(
    victim_id: str,
    source_id: str | None,
    *,
    contributing_source_ids: tuple[str, ...] = (),
    metadata: dict[str, Any] | None = None,
) -> DeathEvent:
    """
    Create a standard successful nighttime kill event.

    Protection systems should prevent this event from being marked
    successful before it reaches the death queue.
    """

    if not victim_id:
        raise DeathResolutionError(
            "Night kill requires a victim ID."
        )

    if source_id == victim_id:
        raise DeathResolutionError(
            "A nighttime killer cannot target itself."
        )

    return DeathEvent(
        victim_id=victim_id,
        cause=DeathCause.NIGHT_KILL,
        primary_source_id=source_id,
        contributing_source_ids=contributing_source_ids,
        successful_kill=True,
        prevented=False,
        metadata=metadata or {},
    )


def create_day_vote_death_event(
    victim_id: str,
    metadata: dict[str, Any] | None = None,
) -> DeathEvent:
    """Create a successful daytime voteout death event."""

    if not victim_id:
        raise DeathResolutionError(
            "Day voteout requires a victim ID."
        )

    return DeathEvent(
        victim_id=victim_id,
        cause=DeathCause.DAY_VOTE,
        primary_source_id=None,
        successful_kill=False,
        prevented=False,
        metadata=metadata or {},
    )


def create_king_elimination_event(
    victim_id: str,
    king_id: str,
    metadata: dict[str, Any] | None = None,
) -> DeathEvent:
    """Create a King elimination event."""

    if not victim_id:
        raise DeathResolutionError(
            "King elimination requires a victim ID."
        )

    if not king_id:
        raise DeathResolutionError(
            "King elimination requires a King source ID."
        )

    if victim_id == king_id:
        raise DeathResolutionError(
            "King cannot eliminate itself."
        )

    return DeathEvent(
        victim_id=victim_id,
        cause=DeathCause.KING_ELIMINATION,
        primary_source_id=king_id,
        contributing_source_ids=(king_id,),
        successful_kill=False,
        prevented=False,
        metadata=metadata or {},
    )


def create_suicide_bomber_event(
    bomber_id: str,
    target_id: str,
    metadata: dict[str, Any] | None = None,
) -> tuple[DeathEvent, DeathEvent]:
    """
    Create the two deaths produced by a successful Suicide Bomber.

    The bomber and target are separate events so the normal death
    queue can process all dependent consequences sequentially.
    """

    if not bomber_id:
        raise DeathResolutionError(
            "Suicide Bomber requires a bomber ID."
        )

    if not target_id:
        raise DeathResolutionError(
            "Suicide Bomber requires a target ID."
        )

    if bomber_id == target_id:
        raise DeathResolutionError(
            "Suicide Bomber cannot target itself."
        )

    shared_metadata = metadata or {}

    bomber_death = DeathEvent(
        victim_id=bomber_id,
        cause=DeathCause.SUICIDE_BOMBER,
        primary_source_id=bomber_id,
        contributing_source_ids=(bomber_id,),
        successful_kill=True,
        prevented=False,
        metadata=deepcopy(shared_metadata),
    )

    target_death = DeathEvent(
        victim_id=target_id,
        cause=DeathCause.SUICIDE_BOMBER,
        primary_source_id=bomber_id,
        contributing_source_ids=(bomber_id,),
        successful_kill=True,
        prevented=False,
        metadata=deepcopy(shared_metadata),
    )

    return bomber_death, target_death