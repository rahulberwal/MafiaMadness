from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from app.engine.enums import DeathCause
from app.engine.types import DeathEvent


class DeathQueueError(Exception):
    """Raised when death-queue processing encounters invalid state."""


@dataclass(frozen=True)
class FinalizedDeath:
    """
    Final representation of one resolved death.

    A death may be caused by a kill, daytime elimination, automatic
    effect, or another death-trigger mechanism.
    """

    victim_id: str
    cause: DeathCause
    primary_source_id: str | None
    contributing_source_ids: tuple[str, ...]
    successful_kill: bool
    prevented: bool
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DeathQueueState:
    """
    Mutable runtime state owned by the death queue.
    """

    pending: deque[DeathEvent] = field(default_factory=deque)
    finalized: list[FinalizedDeath] = field(default_factory=list)
    finalized_victims: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class DeathQueueResult:
    """Result produced after the queue has been completely processed."""

    finalized_deaths: tuple[FinalizedDeath, ...]
    remaining_queue_size: int


def _validate_death_event(event: DeathEvent) -> None:
    """Validate the basic structure of a death event."""

    if not event.victim_id:
        raise DeathQueueError(
            "Death event must contain a victim ID."
        )

    if not isinstance(event.cause, DeathCause):
        raise DeathQueueError(
            "Death event contains an invalid death cause."
        )

    if (
        event.primary_source_id == event.victim_id
        and event.cause not in {DeathCause.SUICIDE_BOMBER, DeathCause.SACRIFICE}
    ):
        raise DeathQueueError(
            "A player cannot be their own primary death source "
            "unless the death is caused by Suicide Bomber."
        )

    if (
        event.victim_id in event.contributing_source_ids
        and event.cause not in {DeathCause.SUICIDE_BOMBER, DeathCause.SACRIFICE}
    ):
        raise DeathQueueError(
            "A victim cannot be listed as their own contributing source "
            "unless the death is caused by Suicide Bomber."
        )


def _is_death_causing_event(event: DeathEvent) -> bool:
    """
    Determine whether the event represents an actual death.

    `successful_kill` describes whether the death was technically a
    kill. It does NOT determine whether the event should enter the
    death queue.

    For example:
    - NIGHT_KILL -> successful_kill=True
    - DAY_VOTE -> successful_kill=False
    - KING_ELIMINATION -> successful_kill=False
    - SUICIDE_BOMBER -> successful_kill=True
    - DEATH_TRIGGER -> successful_kill=True when actually caused
    - AUTOMATIC -> successful_kill=True when actually caused
    """

    if event.prevented:
        return False

    if event.cause in {
        DeathCause.NIGHT_KILL,
        DeathCause.SUICIDE_BOMBER,
    }:
        return event.successful_kill

    if event.cause in {
        DeathCause.DAY_VOTE,
        DeathCause.KING_ELIMINATION,
        DeathCause.DEATH_TRIGGER,
        DeathCause.AUTOMATIC,
        DeathCause.SACRIFICE,
    }:
        return True

    raise DeathQueueError(
        f"Unsupported death cause: '{event.cause}'."
    )


def _merge_source_ids(
    existing: FinalizedDeath,
    event: DeathEvent,
) -> FinalizedDeath:
    """
    Merge additional source information into an existing death.

    Multiple successful killers against one victim produce one final
    death while preserving all contributing sources.
    """

    sources = list(existing.contributing_source_ids)

    if existing.primary_source_id is not None:
        if existing.primary_source_id not in sources:
            sources.append(existing.primary_source_id)

    if event.primary_source_id is not None:
        if event.primary_source_id not in sources:
            sources.append(event.primary_source_id)

    for source_id in event.contributing_source_ids:
        if source_id not in sources:
            sources.append(source_id)

    metadata = deepcopy(existing.metadata)

    if event.metadata:
        for key, value in event.metadata.items():
            if key == "contributing_killer_power_ids":
                existing_map = metadata.get(key)
                if not isinstance(existing_map, dict):
                    existing_map = {}
                if isinstance(value, dict):
                    for source_id, power_id in value.items():
                        if source_id not in existing_map:
                            existing_map[source_id] = deepcopy(power_id)
                    metadata[key] = existing_map
                elif key not in metadata:
                    metadata[key] = deepcopy(value)
            elif key == "killer_power_id":
                # Preserve the primary power while also indexing it by
                # source so later simultaneous killer events can qualify
                # rules such as Converter.
                existing_map = metadata.get("contributing_killer_power_ids")
                if not isinstance(existing_map, dict):
                    existing_map = {}
                source_id = event.primary_source_id
                if source_id is not None and source_id not in existing_map:
                    existing_map[source_id] = deepcopy(value)
                metadata["contributing_killer_power_ids"] = existing_map
            elif key not in metadata:
                metadata[key] = deepcopy(value)

    return FinalizedDeath(
        victim_id=existing.victim_id,
        cause=existing.cause,
        primary_source_id=existing.primary_source_id,
        contributing_source_ids=tuple(sources),
        successful_kill=(
            existing.successful_kill
            or event.successful_kill
        ),
        prevented=(
            existing.prevented
            and event.prevented
        ),
        metadata=metadata,
    )


class DeathQueue:
    """
    Sequential death-resolution queue.

    The queue accepts any event that actually causes a death,
    regardless of whether that death is technically classified as
    a kill or an elimination.

    Responsibilities include:

    - queuing successful deaths,
    - ignoring prevented deaths,
    - ignoring unsuccessful kill attempts,
    - merging multiple deaths against one victim,
    - preserving contributing sources,
    - tracking finalized victims,
    - processing events sequentially.
    """

    def __init__(self) -> None:
        self.state = DeathQueueState()

    def enqueue(self, event: DeathEvent) -> None:
        """
        Add a death-causing event to the queue.

        Prevented events never enter the queue.

        Unsuccessful kill attempts never enter the queue.

        Daytime eliminations such as voteouts and King
        eliminations enter the queue even though their
        `successful_kill` flag is False.

        Suicide Bomber is allowed to identify the bomber as the
        source of the bomber's own death.
        """

        _validate_death_event(event)

        if not _is_death_causing_event(event):
            return

        self.state.pending.append(event)

    def enqueue_many(
        self,
        events: tuple[DeathEvent, ...] | list[DeathEvent],
    ) -> None:
        """Add multiple death events in order."""

        for event in events:
            self.enqueue(event)

    def has_pending(self) -> bool:
        """Return whether unprocessed death events remain."""

        return bool(self.state.pending)

    def pending_count(self) -> int:
        """Return the number of pending death events."""

        return len(self.state.pending)

    def finalized_count(self) -> int:
        """Return the number of unique finalized deaths."""

        return len(self.state.finalized)

    def _find_finalized(
        self,
        victim_id: str,
    ) -> FinalizedDeath | None:
        """Find a finalized death by victim ID."""

        for death in self.state.finalized:
            if death.victim_id == victim_id:
                return death

        return None

    def process_next(self) -> FinalizedDeath | None:
        """
        Process exactly one pending death event.

        If the victim has already died, the new event contributes
        source information to the existing final death rather than
        creating a second final death.
        """

        if not self.state.pending:
            return None

        event = self.state.pending.popleft()

        _validate_death_event(event)

        if not _is_death_causing_event(event):
            return None

        existing = self._find_finalized(event.victim_id)

        if existing is not None:
            merged = _merge_source_ids(
                existing=existing,
                event=event,
            )

            for index, death in enumerate(self.state.finalized):
                if death.victim_id == event.victim_id:
                    self.state.finalized[index] = merged
                    break

            return merged

        finalized = FinalizedDeath(
            victim_id=event.victim_id,
            cause=event.cause,
            primary_source_id=event.primary_source_id,
            contributing_source_ids=event.contributing_source_ids,
            successful_kill=event.successful_kill,
            prevented=event.prevented,
            metadata=deepcopy(event.metadata),
        )

        # Merge all already-queued events for the same victim before the
        # first death-trigger handler runs. These represent simultaneous
        # causes of one final death and must be visible together to rules
        # such as Jester, Granny, and Converter.
        remaining = deque()
        while self.state.pending:
            pending_event = self.state.pending.popleft()
            if pending_event.victim_id == event.victim_id:
                finalized = _merge_source_ids(
                    existing=finalized,
                    event=pending_event,
                )
            else:
                remaining.append(pending_event)
        self.state.pending = remaining

        self.state.finalized.append(finalized)
        self.state.finalized_victims.add(event.victim_id)

        return finalized

    def process_all(self) -> DeathQueueResult:
        """
        Process every pending death until the queue is empty.

        Additional death events can be enqueued while the queue is
        being processed. They will also be processed before this
        method returns.
        """

        while self.state.pending:
            self.process_next()

        return DeathQueueResult(
            finalized_deaths=tuple(self.state.finalized),
            remaining_queue_size=len(self.state.pending),
        )

    def is_finalized_dead(
        self,
        victim_id: str,
    ) -> bool:
        """Return whether a player already has a finalized death."""

        return victim_id in self.state.finalized_victims

    def get_finalized_death(
        self,
        victim_id: str,
    ) -> FinalizedDeath | None:
        """Return a finalized death if one exists."""

        return self._find_finalized(victim_id)

    def clear(self) -> None:
        """Clear all queue state."""

        self.state = DeathQueueState()