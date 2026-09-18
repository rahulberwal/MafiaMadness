from dataclasses import dataclass
from typing import Any, Callable

from app.engine.death_queue import DeathQueue, FinalizedDeath
from app.engine.enums import DeathCause
from app.engine.types import DeathEvent


class DeathTriggerError(Exception):
    """Raised when a death-trigger operation is invalid."""


@dataclass(frozen=True)
class DeathTriggerContext:
    """
    Runtime context supplied to death-trigger handlers.

    `converter_choices` contains server-approved Converter selections
    keyed by Converter player ID. It is intentionally separate from
    client-submitted death metadata.
    """

    players: dict[str, Any]
    death_queue: DeathQueue
    converter_choices: dict[str, str]


@dataclass(frozen=True)
class TriggerResult:
    """Result produced by one death-trigger handler."""

    triggered: bool
    effects: tuple[dict[str, Any], ...] = ()
    message: str | None = None


DeathTriggerHandler = Callable[
    [FinalizedDeath, DeathTriggerContext],
    TriggerResult,
]


# These are explicit Villager-side killing powers that currently
# qualify for Converter.
#
# IMPORTANT:
# Converter qualification is based on the actual killing power
# recorded in the death event, NOT merely on the killer's role,
# alignment, or team.
#
# Arms Dealer supplied-gun killing will be added here after the
# exact configured power ID is verified from the power configuration.
QUALIFYING_CONVERTER_KILL_POWERS = {
    "jack_kill",
    "sergeant_kill",
    "crusader_kill",
}


def _validate_death(
    death: FinalizedDeath,
) -> None:
    """Validate the minimum information required by a trigger."""

    if not death.victim_id:
        raise DeathTriggerError(
            "Death trigger requires a victim ID."
        )

    if not isinstance(death.cause, DeathCause):
        raise DeathTriggerError(
            "Death trigger received an invalid death cause."
        )


def _get_player_role(
    player: Any,
) -> str | None:
    """Read a player's current role from a generic runtime object."""

    if isinstance(player, dict):
        return player.get("current_role")

    return getattr(player, "current_role", None)


def _get_player_alignment(
    player: Any,
) -> str | None:
    """Read a player's current alignment."""

    if isinstance(player, dict):
        return player.get("current_alignment")

    return getattr(player, "current_alignment", None)


def _get_player_team(
    player: Any,
) -> str | None:
    """
    Read a player's current team.

    Runtime player objects normally expose team directly. The statuses
    fallback is supported for lightweight runtime/test objects that carry
    team information inside their status mapping.
    """

    if isinstance(player, dict):
        team = player.get("team")

        if team is not None:
            return team

        statuses = player.get("statuses")

        if isinstance(statuses, dict):
            return statuses.get("team")

        return None

    team = getattr(player, "team", None)

    if team is not None:
        return team

    statuses = getattr(player, "statuses", None)

    if isinstance(statuses, dict):
        return statuses.get("team")

    return None


def _get_player_seat(
    player: Any,
) -> int | None:
    """Read a player's current physical seat."""

    if isinstance(player, dict):
        seat = player.get("seat")
    else:
        seat = getattr(player, "seat", None)

    if seat is None:
        return None

    if not isinstance(seat, int):
        return None

    return seat


def _get_player_powers(
    player: Any,
) -> dict[str, Any]:
    """Read a player's current power state."""

    if isinstance(player, dict):
        powers = player.get("powers")
    else:
        powers = getattr(player, "powers", None)

    if isinstance(powers, dict):
        return powers

    return {}


def _get_player_role_history(
    player: Any,
) -> list[dict[str, Any]]:
    """Read a player's role history."""

    if isinstance(player, dict):
        history = player.get("role_history")
    else:
        history = getattr(player, "role_history", None)

    if isinstance(history, list):
        return history

    return []


def _set_player_field(
    player: Any,
    field_name: str,
    value: Any,
) -> None:
    """Set a runtime player's field for both dict and object states."""

    if isinstance(player, dict):
        player[field_name] = value
    else:
        setattr(player, field_name, value)


def _is_alive(
    player: Any,
) -> bool:
    """Return whether a runtime player is alive."""

    if isinstance(player, dict):
        return bool(player.get("alive", False))

    return bool(getattr(player, "alive", False))


def _is_in_game(
    player: Any,
) -> bool:
    """Return whether a player remains in the game."""

    if isinstance(player, dict):
        return bool(player.get("in_game", False))

    return bool(getattr(player, "in_game", False))


def _is_group_mafia(
    player: Any,
) -> bool:
    """Return whether a player belongs to Group Mafia."""

    return _get_player_team(player) == "GROUP_MAFIA"


def _is_villager_side_player(
    player: Any,
) -> bool:
    """
    Return whether a player is currently on the Villager side.

    This is useful for validating the source of an explicitly recorded
    killing power, but it is NOT sufficient by itself to qualify a
    Converter kill.
    """

    alignment = _get_player_alignment(player)
    team = _get_player_team(player)

    return (
        alignment == "VILLAGER"
        and team == "VILLAGER"
    )


def _get_granny(
    players: dict[str, Any],
) -> tuple[str, Any] | None:
    """
    Find Granny in the current game state.

    Granny may already be marked dead when her death trigger executes.
    """

    for player_id, player in players.items():
        if (
            _get_player_role(player) == "granny"
            and _is_in_game(player)
        ):
            return player_id, player

    return None


def _get_primary_source(
    death: FinalizedDeath,
    players: dict[str, Any],
) -> tuple[str, Any] | None:
    """Resolve the primary death source to a current player."""

    if death.primary_source_id is None:
        return None

    source = players.get(death.primary_source_id)

    if source is None:
        return None

    return death.primary_source_id, source


def _get_living_solo_killers(
    death: FinalizedDeath,
    players: dict[str, Any],
) -> tuple[str, ...]:
    """
    Determine applicable solo killers for Granny retaliation.

    Group Mafia is excluded because it has the separate internal
    sacrifice rule.
    """

    source_ids: list[str] = []

    candidate_ids: list[str] = []

    if death.primary_source_id is not None:
        candidate_ids.append(death.primary_source_id)

    candidate_ids.extend(
        source_id
        for source_id in death.contributing_source_ids
        if source_id not in candidate_ids
    )

    for source_id in candidate_ids:
        if source_id == death.victim_id:
            continue

        source = players.get(source_id)

        if source is None:
            continue

        if not _is_alive(source):
            continue

        if not _is_in_game(source):
            continue

        if _is_group_mafia(source):
            continue

        source_ids.append(source_id)

    return tuple(source_ids)


def _get_living_group_mafia(
    granny_id: str,
    players: dict[str, Any],
) -> tuple[str, ...]:
    """
    Return living Group Mafia members eligible for Granny's sacrifice.
    """

    group_members: list[str] = []

    for player_id, player in players.items():
        if player_id == granny_id:
            continue

        if not _is_group_mafia(player):
            continue

        if not _is_alive(player):
            continue

        if not _is_in_game(player):
            continue

        group_members.append(player_id)

    return tuple(group_members)


def _get_boom_adjacent_players(
    boom_id: str,
    players: dict[str, Any],
) -> tuple[str, ...]:
    """
    Determine the living player(s) currently adjacent to a BOOM.

    Dead and removed players are excluded, so seating closes after
    deaths/leaves.

    There is no wrap-around between first and last living seats.
    """

    boom = players.get(boom_id)

    if boom is None:
        return ()

    boom_seat = _get_player_seat(boom)

    if boom_seat is None:
        return ()

    living_players: list[tuple[int, str]] = []

    for player_id, player in players.items():
        if player_id == boom_id:
            continue

        if not _is_alive(player):
            continue

        if not _is_in_game(player):
            continue

        seat = _get_player_seat(player)

        if seat is None:
            continue

        living_players.append((seat, player_id))

    living_players.sort(key=lambda item: item[0])

    if not living_players:
        return ()

    boom_position = None

    for index, (seat, _) in enumerate(living_players):
        if seat > boom_seat:
            boom_position = index
            break

    adjacent_ids: list[str] = []

    # Nearest living player on the left.
    if boom_position is None:
        left_index = len(living_players) - 1
    else:
        left_index = boom_position - 1

    if left_index >= 0:
        adjacent_ids.append(living_players[left_index][1])

    # Nearest living player on the right.
    if boom_position is not None:
        right_index = boom_position

        if right_index < len(living_players):
            adjacent_ids.append(living_players[right_index][1])

    return tuple(dict.fromkeys(adjacent_ids))


def _get_converter_eligible_targets(
    converter_id: str,
    players: dict[str, Any],
) -> tuple[str, ...]:
    """
    Determine eligible living Villager-side targets for Converter.

    Conversion targets cannot be:
    - Converter itself
    - King
    - Cop / Inspector
    - Joker
    - Speaker

    Candidates are ordered by current seat for deterministic resolution.
    """

    excluded_roles = {
        "king",
        "cop",
        "joker",
        "speaker",
    }

    candidates: list[tuple[int, str]] = []
    candidates_without_seat: list[str] = []

    for player_id, player in players.items():
        if player_id == converter_id:
            continue

        if not _is_alive(player):
            continue

        if not _is_in_game(player):
            continue

        if not _is_villager_side_player(player):
            continue

        if _get_player_role(player) in excluded_roles:
            continue

        seat = _get_player_seat(player)

        if seat is None:
            candidates_without_seat.append(player_id)
        else:
            candidates.append((seat, player_id))

    candidates.sort(key=lambda item: item[0])

    ordered_ids = [player_id for _, player_id in candidates]
    ordered_ids.extend(candidates_without_seat)

    return tuple(ordered_ids)


def _extract_converter_killer_power_ids(
    death: FinalizedDeath,
) -> dict[str, str]:
    """
    Extract the explicit killing power used by each death source.

    Supported metadata formats:

    {
        "killer_power_id": "jack_kill"
    }

    for the primary source, and optionally:

    {
        "killer_power_id": "jack_kill",
        "contributing_killer_power_ids": {
            "player_a": "sergeant_kill",
            "player_b": "jack_kill"
        }
    }

    The explicit power metadata is authoritative for Converter
    qualification.

    We intentionally do not infer a killing power from a player's
    current role.
    """

    metadata = death.metadata

    result: dict[str, str] = {}

    primary_source_id = death.primary_source_id

    primary_power_id = metadata.get("killer_power_id")

    if (
        primary_source_id is not None
        and isinstance(primary_power_id, str)
        and primary_power_id
    ):
        result[primary_source_id] = primary_power_id

    contributing_power_ids = metadata.get(
        "contributing_killer_power_ids"
    )

    if isinstance(contributing_power_ids, dict):
        for source_id, power_id in contributing_power_ids.items():
            if (
                isinstance(source_id, str)
                and source_id
                and isinstance(power_id, str)
                and power_id
            ):
                result[source_id] = power_id

    return result


def _is_qualifying_converter_killer(
    death: FinalizedDeath,
    players: dict[str, Any],
) -> bool:
    """
    Determine whether Converter was killed by a qualifying
    Villager-side killing power.

    Converter qualification requires ALL of the following:

    1. The death was a successful nighttime kill.
    2. The source was a Villager-side player at the time of the kill.
    3. The actual killing power is explicitly recorded.
    4. That power is in the approved Converter-killing-power list.

    Importantly, the source does NOT have to still be alive when this
    trigger runs. Death resolution may kill multiple players in the
    same chain.
    """

    if death.prevented:
        return False

    if death.cause != DeathCause.NIGHT_KILL:
        return False

    if not death.successful_kill:
        return False

    killer_power_ids = _extract_converter_killer_power_ids(
        death=death,
    )

    if not killer_power_ids:
        return False

    candidate_source_ids: list[str] = []

    if death.primary_source_id is not None:
        candidate_source_ids.append(
            death.primary_source_id
        )

    candidate_source_ids.extend(
        source_id
        for source_id in death.contributing_source_ids
        if source_id not in candidate_source_ids
    )

    for source_id in candidate_source_ids:
        power_id = killer_power_ids.get(source_id)

        if power_id not in QUALIFYING_CONVERTER_KILL_POWERS:
            continue

        source = players.get(source_id)

        if source is None:
            continue

        # We intentionally do NOT check alive=True here.
        #
        # The source may have died later in the same death queue.
        # What matters is that the death event recorded the source
        # and its actual killing power.
        if not _is_in_game(source):
            continue

        if not _is_villager_side_player(source):
            continue

        return True

    return False


def _convert_to_normal_mafia(
    player: Any,
) -> None:
    """
    Transform a player into Normal Mafia.

    Original role and original alignment are deliberately untouched.

    Current role/alignment/team are changed, previous powers are lost,
    and the transformation is recorded in role history.
    """

    history = _get_player_role_history(player)

    history.append(
        {
            "role": "normal_mafia",
            "reason": "CONVERTER",
        }
    )

    _set_player_field(
        player,
        "current_role",
        "normal_mafia",
    )

    _set_player_field(
        player,
        "current_alignment",
        "MAFIA",
    )

    _set_player_field(
        player,
        "team",
        "GROUP_MAFIA",
    )

    _set_player_field(
        player,
        "powers",
        {},
    )

    _set_player_field(
        player,
        "role_history",
        history,
    )


def _granny_trigger(
    death: FinalizedDeath,
    context: DeathTriggerContext,
) -> TriggerResult:
    """
    Implement Granny's nighttime retaliation rule.

    Locked rules:

    - Successful nighttime solo kill against Granny:
      Granny dies and applicable solo killer(s) die.
    - Successful Group Mafia kill against Granny:
      one Group Mafia member is internally sacrificed.
    - Protected/no actual kill:
      no Granny retaliation.
    - King elimination:
      no Granny retaliation.
    - Suicide Bomber:
      no Granny retaliation because it is a daytime kill.
    """

    granny_entry = _get_granny(context.players)

    if granny_entry is None:
        return TriggerResult(
            triggered=False,
            message="No Granny is present.",
        )

    granny_id, _ = granny_entry

    if death.victim_id != granny_id:
        return TriggerResult(
            triggered=False,
            message="Death did not affect Granny.",
        )

    if death.prevented:
        return TriggerResult(
            triggered=False,
            message="Granny's death was prevented.",
        )

    if death.cause != DeathCause.NIGHT_KILL:
        return TriggerResult(
            triggered=False,
            message=(
                "This death cause does not trigger "
                "Granny retaliation."
            ),
        )

    if not death.successful_kill:
        return TriggerResult(
            triggered=False,
            message="No successful nighttime kill occurred.",
        )

    source_entry = _get_primary_source(
        death=death,
        players=context.players,
    )

    if source_entry is None:
        return TriggerResult(
            triggered=False,
            message="Nighttime kill has no identifiable source.",
        )

    _, primary_source = source_entry

    # Group Mafia attack:
    # one Group Mafia member is internally sacrificed.
    if _is_group_mafia(primary_source):
        group_members = _get_living_group_mafia(
            granny_id=granny_id,
            players=context.players,
        )

        if not group_members:
            return TriggerResult(
                triggered=True,
                effects=(
                    make_death_trigger_effect(
                        "GRANNY_GROUP_MAFIA_RETALIATION",
                        source_id=granny_id,
                        target_ids=(),
                        data={
                            "mode": "GROUP_MAFIA",
                            "reason": (
                                "No eligible Group Mafia "
                                "sacrifice."
                            ),
                        },
                    ),
                ),
                message=(
                    "Granny was killed by Group Mafia, but no "
                    "living Group Mafia member was available "
                    "for sacrifice."
                ),
            )

        sacrifice_id = group_members[0]

        event = DeathEvent(
            victim_id=sacrifice_id,
            cause=DeathCause.DEATH_TRIGGER,
            primary_source_id=granny_id,
            contributing_source_ids=(granny_id,),
            successful_kill=True,
            prevented=False,
            metadata={
                "trigger": "GRANNY",
                "retaliation": "GROUP_MAFIA_SACRIFICE",
            },
        )

        context.death_queue.enqueue(event)

        return TriggerResult(
            triggered=True,
            effects=(
                make_death_trigger_effect(
                    "GRANNY_GROUP_MAFIA_RETALIATION",
                    source_id=granny_id,
                    target_ids=(sacrifice_id,),
                    data={
                        "mode": "GROUP_MAFIA",
                        "reason": (
                            "One Group Mafia member is "
                            "sacrificed."
                        ),
                    },
                ),
            ),
            message=(
                "Granny triggered Group Mafia "
                "internal sacrifice."
            ),
        )

    # Solo killer attack:
    # Granny and every applicable living solo killer die.
    solo_killers = _get_living_solo_killers(
        death=death,
        players=context.players,
    )

    target_ids = (granny_id,) + solo_killers

    for killer_id in solo_killers:
        event = DeathEvent(
            victim_id=killer_id,
            cause=DeathCause.DEATH_TRIGGER,
            primary_source_id=granny_id,
            contributing_source_ids=(granny_id,),
            successful_kill=True,
            prevented=False,
            metadata={
                "trigger": "GRANNY",
                "retaliation": "SOLO_KILLER_DEATH",
            },
        )

        context.death_queue.enqueue(event)

    return TriggerResult(
        triggered=True,
        effects=(
            make_death_trigger_effect(
                "GRANNY_SOLO_RETALIATION",
                source_id=granny_id,
                target_ids=target_ids,
                data={
                    "mode": "SOLO_KILLER",
                    "reason": (
                        "Granny dies and applicable solo "
                        "killer(s) die."
                    ),
                },
            ),
        ),
        message="Granny triggered solo-killer retaliation.",
    )


def _boom_trigger(
    death: FinalizedDeath,
    context: DeathTriggerContext,
) -> TriggerResult:
    """
    Implement BOOM's death-trigger rule.

    When a BOOM dies, the current living player(s) adjacent to BOOM
    are taken to the grave.

    - Two living adjacent players -> both die.
    - One living adjacent player -> that player dies.
    - No living adjacent players -> no additional death.

    BOOM is a death-trigger mechanic rather than a conventional kill,
    so a BOOM-caused death does not qualify as a nighttime killer
    action for Granny's retaliation rule.
    """

    boom_id = death.victim_id
    boom = context.players.get(boom_id)

    if boom is None:
        raise DeathTriggerError(
            f"BOOM trigger references unknown player '{boom_id}'."
        )

    if _get_player_role(boom) != "boom":
        return TriggerResult(
            triggered=False,
            message="Death did not affect BOOM.",
        )

    adjacent_ids = _get_boom_adjacent_players(
        boom_id=boom_id,
        players=context.players,
    )

    if not adjacent_ids:
        return TriggerResult(
            triggered=True,
            effects=(
                make_death_trigger_effect(
                    "BOOM_ADJACENT_DEATH",
                    source_id=boom_id,
                    target_ids=(),
                    data={
                        "adjacent_count": 0,
                        "reason": (
                            "No living adjacent player."
                        ),
                    },
                ),
            ),
            message=(
                "BOOM triggered with no adjacent "
                "living player."
            ),
        )

    for target_id in adjacent_ids:
        event = DeathEvent(
            victim_id=target_id,
            cause=DeathCause.DEATH_TRIGGER,
            primary_source_id=boom_id,
            contributing_source_ids=(boom_id,),
            successful_kill=False,
            prevented=False,
            metadata={
                "trigger": "BOOM",
                "adjacent_death": True,
            },
        )

        context.death_queue.enqueue(event)

    return TriggerResult(
        triggered=True,
        effects=(
            make_death_trigger_effect(
                "BOOM_ADJACENT_DEATH",
                source_id=boom_id,
                target_ids=adjacent_ids,
                data={
                    "adjacent_count": len(adjacent_ids),
                    "reason": (
                        "Living adjacent player(s) are "
                        "taken to the grave."
                    ),
                },
            ),
        ),
        message="BOOM triggered adjacent player death.",
    )


def _converter_trigger(
    death: FinalizedDeath,
    context: DeathTriggerContext,
) -> TriggerResult:
    """
    Implement Converter's death-trigger rule.

    Converter triggers only when:

    1. Converter actually dies.
    2. The death is a successful nighttime kill.
    3. At least one contributing Villager-side source used an
       explicitly qualifying killing power.

    The Converter then chooses one eligible living Villager.

    The chosen target is supplied through the server-side
    `converter_choices` mapping in DeathTriggerContext. The trigger
    never selects a target automatically.
    """

    converter_id = death.victim_id
    converter = context.players.get(converter_id)

    if converter is None:
        raise DeathTriggerError(
            f"Converter trigger references unknown player "
            f"'{converter_id}'."
        )

    if _get_player_role(converter) != "converter":
        return TriggerResult(
            triggered=False,
            message="Death did not affect Converter.",
        )

    if death.prevented:
        return TriggerResult(
            triggered=False,
            message="Converter's death was prevented.",
        )

    if not _is_qualifying_converter_killer(
        death=death,
        players=context.players,
    ):
        return TriggerResult(
            triggered=False,
            message=(
                "Converter was not killed by an explicitly "
                "qualifying Villager-side killing power."
            ),
        )

    eligible_targets = _get_converter_eligible_targets(
        converter_id=converter_id,
        players=context.players,
    )

    if not eligible_targets:
        return TriggerResult(
            triggered=True,
            effects=(
                make_death_trigger_effect(
                    "CONVERTER_TRANSFORMATION",
                    source_id=converter_id,
                    target_ids=(),
                    data={
                        "reason": (
                            "Converter was killed by a qualifying "
                            "Villager-side killer, but no eligible "
                            "Villager was available for conversion."
                        ),
                    },
                ),
            ),
            message=(
                "Converter triggered, but no eligible "
                "Villager was available."
            ),
        )

    target_id = context.converter_choices.get(converter_id)

    if target_id is None:
        raise DeathTriggerError(
            f"Converter '{converter_id}' has a qualifying death but "
            "no conversion target was selected."
        )

    if target_id not in eligible_targets:
        raise DeathTriggerError(
            f"Converter '{converter_id}' selected invalid conversion "
            f"target '{target_id}'."
        )

    target = context.players[target_id]

    # Capture the role BEFORE transformation.
    previous_role = _get_player_role(target)

    _convert_to_normal_mafia(target)

    return TriggerResult(
        triggered=True,
        effects=(
            make_death_trigger_effect(
                "CONVERTER_TRANSFORMATION",
                source_id=converter_id,
                target_ids=(target_id,),
                data={
                    "from_role": previous_role,
                    "to_role": "normal_mafia",
                    "alignment": "MAFIA",
                    "team": "GROUP_MAFIA",
                    "reason": (
                        "Converter was successfully killed by "
                        "a qualifying Villager-side killer and "
                        "chose this Villager for conversion."
                    ),
                },
            ),
        ),
        message=(
            "Converter transformed the Villager selected by "
            "the Converter."
        ),
    )


def make_death_trigger_effect(
    effect_type: str,
    *,
    source_id: str | None = None,
    target_ids: tuple[str, ...] = (),
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a standard declarative death-trigger effect."""

    if not effect_type:
        raise DeathTriggerError(
            "Death-trigger effect type cannot be empty."
        )

    return {
        "effect_type": effect_type,
        "source_id": source_id,
        "target_ids": target_ids,
        "data": data or {},
    }


def enqueue_trigger_death(
    death_queue: DeathQueue,
    *,
    victim_id: str,
    cause: DeathCause,
    source_id: str | None = None,
    contributing_source_ids: tuple[str, ...] = (),
    metadata: dict[str, Any] | None = None,
) -> None:
    """
    Convenience helper for adding a death caused by a death trigger.
    """

    if not victim_id:
        raise DeathTriggerError(
            "Triggered death requires a victim ID."
        )

    event = DeathEvent(
        victim_id=victim_id,
        cause=cause,
        primary_source_id=source_id,
        contributing_source_ids=contributing_source_ids,
        successful_kill=True,
        prevented=False,
        metadata=metadata or {},
    )

    death_queue.enqueue(event)


class DeathTriggerRegistry:
    """
    Registry for death-trigger handlers.

    Multiple handlers may react to the same death.
    """

    def __init__(self) -> None:
        self._handlers: list[DeathTriggerHandler] = []

    def register(
        self,
        handler: DeathTriggerHandler,
    ) -> None:
        """Register a death-trigger handler."""

        if handler not in self._handlers:
            self._handlers.append(handler)

    def unregister(
        self,
        handler: DeathTriggerHandler,
    ) -> None:
        """Remove a previously registered death-trigger handler."""

        if handler in self._handlers:
            self._handlers.remove(handler)

    def clear(self) -> None:
        """Remove all registered death-trigger handlers."""

        self._handlers.clear()

    def handlers(self) -> tuple[DeathTriggerHandler, ...]:
        """Return currently registered handlers."""

        return tuple(self._handlers)

    def run(
        self,
        death: FinalizedDeath,
        context: DeathTriggerContext,
    ) -> tuple[TriggerResult, ...]:
        """Run every registered handler against one finalized death."""

        _validate_death(death)

        results: list[TriggerResult] = []

        for handler in self._handlers:
            result = handler(
                death,
                context,
            )

            if not isinstance(result, TriggerResult):
                raise DeathTriggerError(
                    "Death-trigger handlers must return TriggerResult."
                )

            results.append(result)

        return tuple(results)


def generic_death_trigger_handler(
    death: FinalizedDeath,
    context: DeathTriggerContext,
) -> TriggerResult:
    """Generic no-op trigger retained as an extension point."""

    _validate_death(death)

    if death.victim_id not in context.players:
        raise DeathTriggerError(
            f"Death trigger references unknown player "
            f"'{death.victim_id}'."
        )

    return TriggerResult(
        triggered=False,
        message="No generic death-trigger rule matched.",
    )


def run_death_triggers(
    death: FinalizedDeath,
    context: DeathTriggerContext,
    registry: DeathTriggerRegistry,
) -> tuple[TriggerResult, ...]:
    """Run registered death-trigger handlers for one death."""

    _validate_death(death)

    return registry.run(
        death=death,
        context=context,
    )


def build_default_registry() -> DeathTriggerRegistry:
    """Build the registry containing currently implemented triggers."""

    registry = DeathTriggerRegistry()

    registry.register(
        generic_death_trigger_handler,
    )

    registry.register(
        _granny_trigger,
    )

    registry.register(
        _boom_trigger,
    )

    registry.register(
        _converter_trigger,
    )

    return registry