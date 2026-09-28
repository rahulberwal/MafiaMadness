from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.engine.action_resolution import ActionResolution, ResolutionEffect
from app.engine.death_queue import DeathQueue, FinalizedDeath
from app.engine.types import DeathEvent
from app.engine.death_resolution import (
    DeathResolutionPlayer,
    DeathResolutionResult,
    DeathResolver,
    create_night_kill_event,
)
from app.engine.enums import DeathCause, ResolutionOutcome
from app.services.runtime_state_transaction import snapshot_runtime_state, restore_runtime_state
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
    record_round_deaths,
    validate_runtime_game_state,
)


class NightResolutionServiceError(Exception):
    """Raised when a night-resolution operation cannot be completed safely."""


@dataclass(frozen=True)
class NightResolutionResult:
    """Result of resolving one complete set of submitted night actions."""

    finalized_deaths: tuple[FinalizedDeath, ...]
    effects: tuple[Any, ...]
    processed_action_count: int
    action_resolutions: tuple[ActionResolution, ...] = ()


class NightResolutionService:
    """
    Application boundary for resolving the effects of a completed night.

    ActionResolver produces declarative action effects. This service applies
    the shared night interaction rules before handing actual deaths to the
    existing DeathQueue/DeathResolver pipeline.
    """

    SUPPORTED_KILL_EFFECTS = {
        "GROUP_MAFIA_KILL_ATTEMPT",
        "NIGHT_KILL_ATTEMPT",
    }

    PROTECTION_POWERS = {
        "protect",
        "save",
        "save_once",
    }

    SPECIAL_PROTECTION_POWERS = {
        "bodyguard_protect",
        "lucky_protect",
        "self_night_immunity",
    }

    def __init__(
        self,
        state: RuntimeGameState,
        death_resolver: DeathResolver | None = None,
    ) -> None:
        validate_runtime_game_state(state)
        self.state = state
        self.death_resolver = death_resolver or DeathResolver()

    @staticmethod
    def _to_resolution_player(
        player: RuntimePlayerState,
    ) -> DeathResolutionPlayer:
        statuses: dict[str, Any]
        if isinstance(player.statuses, dict):
            statuses = dict(player.statuses)
        else:
            statuses = {}

        powers = dict(player.powers) if isinstance(player.powers, dict) else {}
        role_history = (
            list(player.role_history)
            if isinstance(player.role_history, list)
            else []
        )

        return DeathResolutionPlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            seat=player.seat,
            current_role=player.current_role,
            original_role=player.original_role,
            current_alignment=player.current_alignment,
            team=player.team,
            statuses=statuses,
            powers=powers,
            role_history=role_history,
            action_history=(
                list(player.action_history)
                if isinstance(player.action_history, list)
                else []
            ),
            death_info=(
                dict(player.death_info)
                if isinstance(player.death_info, dict)
                else None
            ),
        )

    def _build_death_players(self) -> dict[str, DeathResolutionPlayer]:
        return {
            player_id: self._to_resolution_player(player)
            for player_id, player in self.state.players.items()
        }

    @staticmethod
    def _effect_data(effect: ResolutionEffect) -> dict[str, Any]:
        return dict(effect.data) if isinstance(effect.data, dict) else {}

    @classmethod
    def _power_id(cls, effect: ResolutionEffect) -> str | None:
        data = cls._effect_data(effect)
        power_id = data.get("power_id")
        return power_id if isinstance(power_id, str) else None

    @staticmethod
    def _status_map(player: RuntimePlayerState) -> dict[str, Any]:
        if isinstance(player.statuses, dict):
            return dict(player.statuses)
        if isinstance(player.statuses, list):
            return {str(value): True for value in player.statuses}
        return {}

    def _set_status(self, player_id: str, key: str, value: Any) -> None:
        player = self.state.players[player_id]
        statuses = self._status_map(player)
        if value is None:
            statuses.pop(key, None)
        else:
            statuses[key] = value
        player.statuses = statuses

    @staticmethod
    def _apply_interference_to_resolutions(
        action_resolutions: tuple[ActionResolution, ...],
    ) -> tuple[ActionResolution, ...]:
        """Apply Alcoholic/Brainwasher blocking after every night action is known.

        Actions are collected before resolution, so a blocker must suppress a
        target regardless of which player submitted first. The blocker action
        itself remains effective; only the blocked actor's action effects are
        removed. Power consumption is retained by keeping the actor's updated
        power state, while target-side mutations from the blocked action are
        discarded.
        """
        blocked_actor_ids: set[str] = set()
        for resolution in action_resolutions:
            for effect in resolution.effects:
                if effect.effect_type in {"PLAYER_ROLE_BLOCKED", "BRAINWASHED"} and len(effect.target_ids) == 1:
                    blocked_actor_ids.add(effect.target_ids[0])

        if not blocked_actor_ids:
            return action_resolutions

        effective: list[ActionResolution] = []
        for resolution in action_resolutions:
            actor_id = resolution.result.actor_id
            if actor_id not in blocked_actor_ids:
                effective.append(resolution)
                continue

            # A blocked action must not apply its target/role/status effects,
            # but using a one-time/limited power is still a use of that power.
            # The resolver may already have decremented the actor's power in
            # updated_player_states, so preserve only that actor-side power
            # mutation and discard all other state changes from the blocked action.
            consumed_state = resolution.updated_player_states or {}
            actor_state = consumed_state.get(actor_id)
            preserved_state = None
            if isinstance(actor_state, dict) and isinstance(actor_state.get("powers"), dict):
                preserved_state = {"powers": deepcopy(actor_state["powers"])}

            effective.append(
                ActionResolution(
                    result=type(resolution.result)(
                        outcome=ResolutionOutcome.NO_EFFECT,
                        actor_id=resolution.result.actor_id,
                        action_kind=resolution.result.action_kind,
                        power_id=resolution.result.power_id,
                        target_ids=resolution.result.target_ids,
                        successful_targets=(),
                        blocked_targets=resolution.result.target_ids,
                        message="Your nighttime action was blocked.",
                    ),
                    effects=(),
                    updated_player_states=(
                        {actor_id: preserved_state}
                        if preserved_state is not None
                        else None
                    ),
                )
            )
        return tuple(effective)

    def _build_effects(
        self,
        action_resolutions: tuple[ActionResolution, ...],
    ) -> list[ResolutionEffect]:
        effects: list[ResolutionEffect] = []
        for resolution in action_resolutions:
            if not isinstance(resolution, ActionResolution):
                raise NightResolutionServiceError(
                    "Night resolutions must contain ActionResolution objects."
                )
            effects.extend(resolution.effects)

        # Deterministic night ordering requires Alcoholic/Brainwasher
        # interference to suppress the target's submitted action regardless
        # of submission order.  Information actions are represented by
        # declarative effects too, so this filtering also prevents a blocked
        # action from reaching the later application layer.
        blocked_actor_ids = {
            effect.target_ids[0]
            for effect in effects
            if (
                effect.effect_type == "PLAYER_ROLE_BLOCKED"
                and len(effect.target_ids) == 1
            )
        }
        brainwashed_actor_ids = {
            effect.target_ids[0]
            for effect in effects
            if (
                effect.effect_type == "BRAINWASHED"
                and len(effect.target_ids) == 1
            )
        }

        filtered: list[ResolutionEffect] = []
        interference_effect_types = {
            "PLAYER_ROLE_BLOCKED",
            "BRAINWASHED",
        }
        for effect in effects:
            if effect.effect_type in interference_effect_types:
                filtered.append(effect)
                continue
            if effect.actor_id in blocked_actor_ids or effect.actor_id in brainwashed_actor_ids:
                continue
            filtered.append(effect)

        return filtered

    def _collect_interaction_state(
        self,
        effects: list[ResolutionEffect],
    ) -> tuple[set[str], list[tuple[str, str]], dict[str, list[tuple[str, str]]]]:
        """Collect blocks, redirects, and protections before resolving kills."""
        blocked: set[str] = set()
        redirects: list[tuple[str, str]] = []
        protections: dict[str, list[tuple[str, str]]] = {}

        for effect in effects:
            power_id = self._power_id(effect)
            if power_id == "role_block" and len(effect.target_ids) == 1:
                blocked.add(effect.target_ids[0])
            elif power_id == "redirect" and len(effect.target_ids) == 2:
                redirects.append((effect.target_ids[0], effect.target_ids[1]))
            elif power_id in self.PROTECTION_POWERS | self.SPECIAL_PROTECTION_POWERS:
                targets = effect.target_ids
                if power_id == "self_night_immunity" and not targets:
                    targets = (effect.actor_id,)
                if len(targets) == 1:
                    protections.setdefault(targets[0], []).append(
                        (power_id, effect.actor_id)
                    )

        return blocked, redirects, protections

    @staticmethod
    def _redirect_target(target_id: str, redirects: list[tuple[str, str]]) -> str:
        """Apply Bus Driver swaps in declaration order."""
        current = target_id
        for first, second in redirects:
            if current == first:
                current = second
            elif current == second:
                current = first
        return current

    def _enqueue_effect(
        self,
        queue: DeathQueue,
        effect: ResolutionEffect,
        *,
        blocked: set[str],
        redirects: list[tuple[str, str]],
        protections: dict[str, list[tuple[str, str]]],
    ) -> bool:
        if effect.effect_type not in self.SUPPORTED_KILL_EFFECTS:
            return False

        if len(effect.target_ids) != 1:
            raise NightResolutionServiceError(
                f"Night kill effect '{effect.effect_type}' must contain exactly one target."
            )

        if effect.actor_id in blocked:
            return False

        target_id = self._redirect_target(effect.target_ids[0], redirects)
        if target_id not in self.state.players:
            raise NightResolutionServiceError(
                f"Night kill effect references unknown target '{target_id}'."
            )

        if effect.actor_id not in self.state.players:
            raise NightResolutionServiceError(
                f"Night kill effect references unknown actor '{effect.actor_id}'."
            )

        data = self._effect_data(effect)
        killer_power_id = data.get("killer_power_id")
        if effect.effect_type == "GROUP_MAFIA_KILL_ATTEMPT":
            killer_power_id = killer_power_id or "group_mafia_kill"

        target = self.state.players[target_id]
        target_protections = protections.get(target_id, [])
        target_is_joker = target.current_role == "joker"
        joker_hunter_attack = killer_power_id == "kill_joker"

        # While the player remains King, the v1.2 rules allow only Jack and
        # Sergeant to kill King at night. This is a role-level night immunity,
        # so it is checked before ordinary protections and applies equally to
        # Mafia, outsider, gun, Thorne, and other solo-kill sources.
        if target.current_role == "king" and killer_power_id not in {
            "jack_kill",
            "sergeant_kill",
        }:
            return False

        # Joker immunity is passive and is bypassed only by Joker Hunter.
        if target_is_joker and not joker_hunter_attack:
            return False

        # Commuter's self-immunity is represented by its active power state.
        if target_id == effect.actor_id:
            actor_power = self.state.players[target_id].powers or {}
            immunity = actor_power.get("self_night_immunity")
            if isinstance(immunity, dict) and immunity.get("enabled", True):
                return False

        # A saved target survives every nighttime kill source. Protections do
        # not stack; the first applicable protection determines the outcome.
        if target_protections:
            protection_power, protector_id = target_protections[0]
            solo_attack = effect.effect_type == "NIGHT_KILL_ATTEMPT"

            if protection_power in {"bodyguard_protect", "lucky_protect"}:
                # Both defensive roles trigger only when an actual kill attempt
                # reaches the protected target. The target survives. Bodyguard
                # bleeds once; LuckyGuard dies once. Neither defensive role
                # treats a Mafia group as a solo attacker.
                if protection_power == "bodyguard_protect":
                    self._set_status(protector_id, "bodyguard_bleeding", True)
                    bodyguard = self.state.players[protector_id]
                    statuses = self._status_map(bodyguard)
                    notifications = list(statuses.get("private_notifications") or [])
                    notifications.append({
                        "type": "BODYGUARD_BLEEDING",
                        "message": "You are bleeding.",
                        "round_number": self.state.phase_state.round_number,
                    })
                    statuses["private_notifications"] = notifications[-10:]
                    bodyguard.statuses = statuses
                    if solo_attack:
                        queue.enqueue(
                            create_night_kill_event(
                                victim_id=effect.actor_id,
                                source_id=protector_id,
                                metadata={"cause": "BODYGUARD_RETALIATION", "round_number": self.state.phase_state.round_number},
                            )
                        )
                else:
                    queue.enqueue(
                        create_night_kill_event(
                            victim_id=protector_id,
                            source_id=effect.actor_id,
                            metadata={"cause": "LUCKY_GUARD_RETALIATION", "round_number": self.state.phase_state.round_number},
                        )
                    )
                    if solo_attack:
                        queue.enqueue(
                            create_night_kill_event(
                                victim_id=effect.actor_id,
                                source_id=protector_id,
                                metadata={"cause": "LUCKY_GUARD_RETALIATION", "round_number": self.state.phase_state.round_number},
                            )
                        )
                return False

            return False

        # A bleeding Bodyguard must be saved during the following night.
        # The status is handled before normal attacks are processed.
        return self._enqueue_kill_event(
            queue,
            effect,
            target_id=target_id,
            killer_power_id=killer_power_id,
        )

    def _enqueue_kill_event(
        self,
        queue: DeathQueue,
        effect: ResolutionEffect,
        *,
        target_id: str,
        killer_power_id: str | None,
    ) -> bool:
        metadata: dict[str, Any] = {
            "effect_type": effect.effect_type,
            "round_number": self.state.phase_state.round_number,
        }
        if killer_power_id is not None:
            metadata["killer_power_id"] = killer_power_id

        queue.enqueue(
            create_night_kill_event(
                victim_id=target_id,
                source_id=effect.actor_id,
                metadata=metadata,
            )
        )
        return True

    def _resolve_bleeding_bodyguards(
        self,
        queue: DeathQueue,
        protections: dict[str, list[tuple[str, str]]],
    ) -> None:
        """Resolve the delayed Bodyguard bleed at the following night."""
        for player_id, player in self.state.players.items():
            if not player.alive:
                continue
            statuses = self._status_map(player)
            if not statuses.get("bodyguard_bleeding"):
                continue

            if protections.get(player_id):
                self._set_status(player_id, "bodyguard_bleeding", None)
                continue

            queue.enqueue(
                create_night_kill_event(
                    victim_id=player_id,
                    source_id=None,
                    metadata={"cause": "BODYGUARD_BLEEDING", "round_number": self.state.phase_state.round_number},
                )
            )

    def _build_death_queue(
        self,
        action_resolutions: tuple[ActionResolution, ...],
    ) -> tuple[DeathQueue, int]:
        queue = DeathQueue()
        processed = 0
        effects = self._build_effects(action_resolutions)
        blocked, redirects, protections = self._collect_interaction_state(effects)

        # Persist which players actually received a valid protection during
        # this night. This marker intentionally survives into the following
        # DAY so daytime special kills (notably Suicide Bomber) can distinguish
        # a player saved last night from an ordinary target. It is replaced
        # at the start of each subsequent night.
        for player_id, player in self.state.players.items():
            statuses = self._status_map(player)
            statuses.pop("protected_last_night", None)
            player.statuses = statuses
        for target_id in protections:
            if target_id in self.state.players:
                self._set_status(target_id, "protected_last_night", True)

        self._resolve_bleeding_bodyguards(queue, protections)

        # Shogun retaliates against successful direct Brainwasher/Corruptor/Framer use.
        for effect in effects:
            if effect.effect_type != "SHOGUN_RETALIATION" or effect.actor_id in blocked:
                continue
            if len(effect.target_ids) != 1:
                continue
            attacker_id = effect.target_ids[0]
            if attacker_id not in self.state.players or not self.state.players[attacker_id].alive:
                continue
            shogun_id = effect.data.get("shogun_id")
            queue.enqueue(DeathEvent(victim_id=attacker_id, cause=DeathCause.DEATH_TRIGGER, primary_source_id=shogun_id, contributing_source_ids=(shogun_id,) if isinstance(shogun_id, str) else (), successful_kill=True, prevented=False, metadata={"trigger": "SHOGUN", "power_id": effect.data.get("power_id"), "round_number": self.state.phase_state.round_number}))

        for effect in effects:
            if self._enqueue_effect(
                queue,
                effect,
                blocked=blocked,
                redirects=redirects,
                protections=protections,
            ):
                processed += 1

        return queue, processed

    @staticmethod
    def _death_info(death: FinalizedDeath) -> dict[str, Any]:
        return {
            "cause": death.cause.value,
            "primary_source_id": death.primary_source_id,
            "contributing_source_ids": list(death.contributing_source_ids),
            "successful_kill": death.successful_kill,
            "prevented": death.prevented,
            "metadata": dict(death.metadata),
        }

    def _apply_action_resolution_states(
        self,
        action_resolutions: tuple[ActionResolution, ...],
    ) -> None:
        """Apply resolver state mutations at the actual night boundary."""
        for resolution in action_resolutions:
            updated = resolution.updated_player_states
            if not updated:
                continue
            for player_id, data in updated.items():
                player = self.state.players.get(player_id)
                if player is None:
                    raise NightResolutionServiceError(
                        f"Action resolution returned unknown player '{player_id}'."
                    )
                if "alive" in data:
                    player.alive = data["alive"]
                if "in_game" in data:
                    player.in_game = data["in_game"]
                if "original_role" in data:
                    player.original_role = data["original_role"]
                if "current_role" in data:
                    player.current_role = data["current_role"]
                if "original_alignment" in data:
                    player.original_alignment = data["original_alignment"]
                if "current_alignment" in data:
                    player.current_alignment = data["current_alignment"]
                if "team" in data:
                    player.team = data["team"]
                if "statuses" in data:
                    player.statuses = dict(data["statuses"]) if isinstance(data["statuses"], dict) else (list(data["statuses"]) if data["statuses"] is not None else {})
                if "powers" in data:
                    player.powers = dict(data["powers"])
                if "role_history" in data:
                    player.role_history = list(data["role_history"] or [])
                if "action_history" in data:
                    player.action_history = list(data["action_history"] or [])
                if "death_info" in data:
                    player.death_info = dict(data["death_info"]) if isinstance(data["death_info"], dict) else None
                if "metadata" in data:
                    player.metadata = dict(data["metadata"])

    def _apply_non_death_effects(
        self,
        action_resolutions: tuple[ActionResolution, ...],
        finalized_deaths: tuple[FinalizedDeath, ...] = (),
    ) -> None:
        """Apply declarative action effects that do not belong to death resolution."""
        for resolution in action_resolutions:
            for effect in resolution.effects:
                if effect.effect_type == "GRANNY_GROUP_MAFIA_SACRIFICE_PENDING":
                    data = self._effect_data(effect)
                    eligible_ids = [
                        player_id for player_id in data.get("eligible_ids", [])
                        if player_id in self.state.players
                        and self.state.players[player_id].alive
                        and self.state.players[player_id].in_game
                        and self.state.players[player_id].team == "GROUP_MAFIA"
                    ]
                    self.state.metadata["granny_sacrifice_pending"] = {
                        "round_number": self.state.phase_state.round_number,
                        "granny_id": effect.actor_id,
                        "eligible_ids": eligible_ids,
                        "stage": "PRIMARY",
                        "votes": {},
                        "tied_ids": [],
                        "selected_target_id": None,
                        "resolved": False,
                    }

                if effect.effect_type == "RESURRECT":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "RESURRECT effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    if target is None:
                        raise NightResolutionServiceError(
                            f"Resurrection references unknown player '{effect.target_ids[0]}'."
                        )
                    if not target.in_game:
                        raise NightResolutionServiceError(
                            "A player who has left the game cannot be resurrected."
                        )
                    target.alive = True
                    target.death_info = None

                    ownership = dict(self.state.metadata.get("role_power_ownership") or {})
                    ownership_record = ownership.get(target.player_id)
                    if isinstance(ownership_record, dict):
                        stolen = {value for value in ownership_record.get("power_ids", []) if isinstance(value, str)}
                        if stolen:
                            target.powers = {
                                key: value for key, value in dict(target.powers or {}).items()
                                if key not in stolen
                            }

                    if self._effect_data(effect).get("newest_seat"):
                        highest_seat = max(
                            (player.seat for player in self.state.players.values() if player.player_id != target.player_id),
                            default=0,
                        )
                        target.seat = highest_seat + 1

                    # Witch resurrection consumes Undertaker's one-time delayed
                    # return allowance when Undertaker is resurrected early.
                    if target.current_role == "undertaker":
                        undertaker_statuses = self._status_map(target)
                        if undertaker_statuses.get("undertaker_return_round") is not None:
                            undertaker_statuses.pop("undertaker_return_round", None)
                            undertaker_statuses["undertaker_return_used"] = True
                            target.statuses = undertaker_statuses

                    # If this player was the target of Thorne's copy, Thorne
                    # returns to Normal Villager when the original is Witch-resurrected.
                    for possible_thorne in self.state.players.values():
                        thorne_statuses = self._status_map(possible_thorne)
                        if thorne_statuses.get("thorne_copied_from") != target.player_id:
                            continue
                        possible_thorne.current_role = "normal_villager"
                        possible_thorne.current_alignment = "VILLAGER"
                        possible_thorne.team = "VILLAGER"
                        possible_thorne.powers = {}
                        thorne_statuses.pop("thorne_copied_from", None)
                        possible_thorne.statuses = thorne_statuses
                        history = list(possible_thorne.role_history or [])
                        history.append({
                            "role": "normal_villager",
                            "source": "THORNE_ORIGINAL_RETURN",
                            "source_player_id": target.player_id,
                        })
                        possible_thorne.role_history = history

                elif effect.effect_type == "VILLAGE_SILENCED":
                    data = self._effect_data(effect)
                    self.state.metadata["village_silenced_until_round"] = data.get(
                        "silenced_until_round", self.state.phase_state.round_number + 1
                    )

                elif effect.effect_type == "PLAYER_MUTED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "PLAYER_MUTED effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    if target is None:
                        raise NightResolutionServiceError(
                            "PLAYER_MUTED references an unknown player."
                        )
                    statuses = self._status_map(target)
                    statuses["muted_until_round"] = self._effect_data(effect).get(
                        "muted_until_round", self.state.phase_state.round_number + 1
                    )
                    target.statuses = statuses

                elif effect.effect_type == "BRAINWASHED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "BRAINWASHED effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    if target is None:
                        raise NightResolutionServiceError(
                            "BRAINWASHED references an unknown player."
                        )
                    statuses = self._status_map(target)
                    statuses["brainwashed"] = True
                    target.statuses = statuses

                elif effect.effect_type == "CORRUPTED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "CORRUPTED effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    actor = self.state.players.get(effect.actor_id)
                    if target is None or actor is None:
                        raise NightResolutionServiceError(
                            "CORRUPTED references an unknown player."
                        )
                    target_statuses = self._status_map(target)
                    target_statuses["corrupted"] = True
                    target_statuses["corrupted_by"] = effect.actor_id
                    target.statuses = target_statuses
                    actor_statuses = self._status_map(actor)
                    actor_statuses["corrupt_target_id"] = target.player_id
                    actor.statuses = actor_statuses

                elif effect.effect_type == "FRAMED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "FRAMED effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    if target is None:
                        raise NightResolutionServiceError(
                            "FRAMED references an unknown player."
                        )
                    statuses = self._status_map(target)
                    statuses["framed"] = True
                    statuses["framed_by"] = effect.actor_id
                    target.statuses = statuses

                elif effect.effect_type == "GUN_GRANTED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "GUN_GRANTED effect must contain exactly one target."
                        )
                    target = self.state.players.get(effect.target_ids[0])
                    if target is None:
                        raise NightResolutionServiceError(
                            "GUN_GRANTED references an unknown player."
                        )

                elif effect.effect_type == "ROLE_INFORMATION_REVEALED":
                    actor = self.state.players.get(effect.actor_id)
                    if actor is None:
                        raise NightResolutionServiceError(
                            "ROLE_INFORMATION_REVEALED references an unknown actor."
                        )
                    data = self._effect_data(effect)
                    if data.get("private_to_actor", False):
                        statuses = self._status_map(actor)
                        notifications = list(statuses.get("private_notifications") or [])
                        information = data.get("information", "result")
                        value = data.get("value", "unknown")
                        notifications.append({
                            "type": "NIGHT_INFORMATION",
                            "message": f"{information.title()}: {value}.",
                            "round_number": self.state.phase_state.round_number,
                        })
                        statuses["private_notifications"] = notifications[-10:]
                        actor.statuses = statuses

                elif effect.effect_type == "DEAD_ROLE_REQUEST":
                    actor = self.state.players.get(effect.actor_id)
                    if actor is None:
                        raise NightResolutionServiceError(
                            "DEAD_ROLE_REQUEST references an unknown actor."
                        )
                    # The Speaker reveal is a next-Morning effect.  Do not expose
                    # a partial result during Night; the authoritative dead-role
                    # list is computed after all Night deaths have been finalized.
                    self.state.metadata["speaker_dead_role_reveal_pending"] = {
                        "speaker_id": actor.player_id,
                        "night_round": self.state.phase_state.round_number,
                    }

                elif effect.effect_type == "THORNE_COPY_ON_SUCCESS":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "THORNE_COPY_ON_SUCCESS must contain exactly one target."
                        )
                    target_id = effect.target_ids[0]
                    actor = self.state.players.get(effect.actor_id)
                    target = self.state.players.get(target_id)
                    if actor is None or target is None:
                        raise NightResolutionServiceError(
                            "Thorne effect references an unknown player."
                        )
                    if not any(death.victim_id == target_id for death in finalized_deaths):
                        continue

                    data = self._effect_data(effect)
                    actor.current_role = data.get("target_role")
                    actor.current_alignment = data.get("target_alignment")
                    actor.team = data.get("target_team")
                    actor.powers = dict(data.get("target_powers") or {})
                    statuses = dict(data.get("target_statuses") or {})
                    statuses.pop("death_info", None)
                    statuses["thorne_copied_from"] = target_id
                    actor.statuses = statuses
                    history = list(actor.role_history or [])
                    history.append({
                        "role": actor.current_role,
                        "source": "THORNE_COPY",
                        "source_player_id": target_id,
                    })
                    actor.role_history = history

                elif effect.effect_type == "ROLE_COPIED":
                    if len(effect.target_ids) != 1:
                        raise NightResolutionServiceError(
                            "ROLE_COPIED effect must contain exactly one target."
                        )
                    actor = self.state.players.get(effect.actor_id)
                    target = self.state.players.get(effect.target_ids[0])
                    if actor is None or target is None:
                        raise NightResolutionServiceError(
                            "Role-copy effect references an unknown player."
                        )

                    data = self._effect_data(effect)
                    copied_role = data.get("copied_role")
                    if not isinstance(copied_role, str):
                        raise NightResolutionServiceError(
                            "ROLE_COPIED effect is missing copied_role."
                        )

                    actor.current_role = copied_role
                    actor.current_alignment = data.get("copied_alignment")
                    actor.team = data.get("copied_team")
                    actor.powers = dict(target.powers or {})
                    if data.get("ownership_transfer"):
                        ownership = dict(self.state.metadata.get("role_power_ownership") or {})
                        stolen_power_ids = [
                            value for value in data.get("stolen_power_ids", [])
                            if isinstance(value, str)
                        ]
                        ownership[target.player_id] = {
                            "owner_player_id": actor.player_id,
                            "role_id": copied_role,
                            "power_ids": stolen_power_ids,
                        }
                        self.state.metadata["role_power_ownership"] = ownership
                    history = list(actor.role_history or [])
                    history.append(
                        {
                            "role": copied_role,
                            "source": "POWER_COPY",
                            "source_player_id": target.player_id,
                        }
                    )
                    actor.role_history = history

    def _apply_result(
        self,
        result: DeathResolutionResult,
    ) -> None:
        for player_id, resolved_player in result.updated_players.items():
            runtime_player = self.state.players.get(player_id)
            if runtime_player is None:
                raise NightResolutionServiceError(
                    f"Death resolution returned unknown player '{player_id}'."
                )

            runtime_player.alive = resolved_player.alive
            runtime_player.in_game = resolved_player.in_game
            runtime_player.current_role = resolved_player.current_role
            runtime_player.original_role = resolved_player.original_role
            runtime_player.current_alignment = resolved_player.current_alignment
            runtime_player.team = resolved_player.team
            runtime_player.statuses = dict(resolved_player.statuses)
            runtime_player.powers = dict(resolved_player.powers)
            runtime_player.role_history = list(resolved_player.role_history)
            runtime_player.action_history = list(resolved_player.action_history)
            runtime_player.death_info = (
                dict(resolved_player.death_info)
                if resolved_player.death_info is not None
                else None
            )

        for death in result.finalized_deaths:
            runtime_player = self.state.players[death.victim_id]
            runtime_player.alive = False
            runtime_player.death_info = self._death_info(death)

    def resolve_granny_sacrifice(self, target_id: str) -> tuple[FinalizedDeath, ...]:
        """Resolve the pending Granny Group Mafia sacrifice after the vote."""
        pending = self.state.metadata.get("granny_sacrifice_pending")
        if not isinstance(pending, dict) or pending.get("resolved"):
            raise NightResolutionServiceError("No pending Granny sacrifice is awaiting resolution.")
        eligible_ids = {value for value in pending.get("eligible_ids", []) if isinstance(value, str)}
        if target_id not in eligible_ids:
            raise NightResolutionServiceError("The selected sacrifice target is not eligible.")
        target = self.state.players.get(target_id)
        if target is None or not target.alive or not target.in_game or target.team != "GROUP_MAFIA":
            raise NightResolutionServiceError("The selected sacrifice target is no longer eligible.")

        runtime_snapshot = snapshot_runtime_state(self.state)
        try:
            queue = DeathQueue()
            queue.enqueue(DeathEvent(
                victim_id=target_id,
                cause=DeathCause.DEATH_TRIGGER,
                primary_source_id=pending.get("granny_id"),
                contributing_source_ids=(pending.get("granny_id"),) if isinstance(pending.get("granny_id"), str) else (),
                successful_kill=True,
                prevented=False,
                metadata={
                    "trigger": "GRANNY",
                    "retaliation": "GROUP_MAFIA_SACRIFICE",
                },
            ))
            result = self.death_resolver.resolve(
                queue=queue,
                players=self._build_death_players(),
            )
            self._apply_result(result)
            record_round_deaths(
                self.state,
                round_number=self.state.phase_state.round_number,
                deaths=[{
                    "player_id": death.victim_id,
                    "alignment": self.state.players[death.victim_id].current_alignment or "UNKNOWN",
                    "role": self.state.players[death.victim_id].current_role,
                    "cause": death.cause.value,
                    "phase": "NIGHT",
                } for death in result.finalized_deaths],
            )
            pending["selected_target_id"] = target_id
            pending["resolved"] = True
            pending["votes"] = dict(pending.get("votes") or {})
            self.state.metadata["granny_sacrifice_pending"] = pending
            return result.finalized_deaths
        except Exception:
            restore_runtime_state(self.state, runtime_snapshot)
            raise

    def resolve(
        self,
        action_resolutions: tuple[ActionResolution, ...] = (),
        *,
        converter_choices: dict[str, str] | None = None,
    ) -> NightResolutionResult:
        runtime_snapshot = snapshot_runtime_state(self.state)
        try:
            validate_runtime_game_state(self.state)

            effective_resolutions = self._apply_interference_to_resolutions(
                action_resolutions
            )
            self._apply_action_resolution_states(effective_resolutions)
            queue, processed_count = self._build_death_queue(
                action_resolutions=effective_resolutions,
            )

            players = self._build_death_players()
    
            death_result = self.death_resolver.resolve(
                queue=queue,
                players=players,
                converter_choices=converter_choices,
            )
    
            self._apply_result(death_result)
            for death_effect in death_result.effects:
                if death_effect.effect_type == "GRANNY_GROUP_MAFIA_SACRIFICE_PENDING":
                    eligible_ids = [
                        player_id for player_id in death_effect.data.get("eligible_ids", [])
                        if player_id in self.state.players
                        and self.state.players[player_id].alive
                        and self.state.players[player_id].in_game
                        and self.state.players[player_id].team == "GROUP_MAFIA"
                    ]
                    self.state.metadata["granny_sacrifice_pending"] = {
                        "round_number": self.state.phase_state.round_number,
                        "granny_id": death_effect.source_id,
                        "eligible_ids": eligible_ids,
                        "stage": "PRIMARY",
                        "votes": {},
                        "tied_ids": [],
                        "selected_target_id": None,
                        "resolved": False,
                    }
            record_round_deaths(
                self.state,
                round_number=self.state.phase_state.round_number,
                deaths=[
                    {
                        "player_id": death.victim_id,
                        "alignment": (
                            self.state.players[death.victim_id].current_alignment
                            or "UNKNOWN"
                        ),
                        "role": self.state.players[death.victim_id].current_role,
                        "cause": death.cause.value,
                        "phase": "NIGHT",
                    }
                    for death in death_result.finalized_deaths
                ],
            )
            self._apply_non_death_effects(
                effective_resolutions,
                finalized_deaths=death_result.finalized_deaths,
            )
    
            # Frame and supplied guns are night-scoped mechanics. The gun is
            # available for the current night only; frame state expires after
            # the night's investigations have resolved.
            for player in self.state.players.values():
                statuses = self._status_map(player)
                if statuses.get("framed"):
                    statuses.pop("framed", None)
                    statuses.pop("framed_by", None)
                    player.statuses = statuses
                if isinstance(player.powers, dict) and "gun_kill" in player.powers:
                    player.powers = dict(player.powers)
                    player.powers.pop("gun_kill", None)
    
            return NightResolutionResult(
                finalized_deaths=death_result.finalized_deaths,
                effects=death_result.effects,
                processed_action_count=processed_count,
                action_resolutions=effective_resolutions,
            )
        except Exception:
            restore_runtime_state(self.state, runtime_snapshot)
            raise
