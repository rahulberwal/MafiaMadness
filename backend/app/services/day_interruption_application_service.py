from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.engine.day_interruption import (
    DayInterruptionKind,
    DayInterruptionRequest,
    DayInterruptionResolution,
    DayInterruptionResolver,
)
from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import (
    DeathResolutionPlayer,
    DeathResolver,
    create_king_elimination_event,
    create_suicide_bomber_event,
)
from app.engine.game_state import RuntimeGameState, record_round_deaths
from app.engine.phase_transition import GamePhase
from app.models.event_types import (
    DAY_INTERRUPTION_CANCELLED,
    DAY_INTERRUPTION_GOD_DECISION_REQUIRED,
    DAY_INTERRUPTION_RESOLVED,
    KING_ACTIVATED,
    SB_ACTIVATED,
)
from app.services.game_application_service import GameApplicationService
from app.services.game_persistence import GamePersistence
from app.services.runtime_state_transaction import snapshot_runtime_state, restore_runtime_state


class DayInterruptionApplicationServiceError(Exception):
    """Raised when a daytime interruption cannot be applied safely."""


@dataclass(frozen=True)
class DayInterruptionApplicationResponse:
    """Application-level result for one daytime interruption resolution."""

    resolution: DayInterruptionResolution
    phase: GamePhase


class DayInterruptionApplicationService:
    """Apply King/Suicide Bomber daytime interruptions to a live game."""

    REQUESTS_KEY = "day_interruption_requests"
    PENDING_KEY = "day_interruption_pending"
    RESOLVED_KEY = "day_interruption_resolved"

    def __init__(
        self,
        session: Session,
        state: RuntimeGameState,
        resolver: DayInterruptionResolver | None = None,
        death_resolver: DeathResolver | None = None,
    ) -> None:
        self.session = session
        self.state = state
        self.resolver = resolver or DayInterruptionResolver()
        self.death_resolver = death_resolver or DeathResolver()
        self.persistence = GamePersistence(session)

    def _require_day(self) -> None:
        if self.state.phase_state.phase != GamePhase.DAY:
            raise DayInterruptionApplicationServiceError(
                "Daytime interruptions are only available during DAY."
            )

    def _request_dict(self, request: DayInterruptionRequest) -> dict[str, Any]:
        return {
            "request_id": request.request_id,
            "actor_id": request.actor_id,
            "kind": request.kind.value,
            "target_id": request.target_id,
            "accepted_at": request.accepted_at,
        }

    def _load_requests(self) -> tuple[DayInterruptionRequest, ...]:
        raw = self.state.metadata.get(self.REQUESTS_KEY, [])
        if not isinstance(raw, list):
            raise DayInterruptionApplicationServiceError(
                "Runtime daytime interruption state is invalid."
            )

        requests: list[DayInterruptionRequest] = []
        for item in raw:
            if not isinstance(item, dict):
                raise DayInterruptionApplicationServiceError(
                    "Runtime daytime interruption request is invalid."
                )
            try:
                requests.append(
                    DayInterruptionRequest(
                        request_id=str(item["request_id"]),
                        actor_id=str(item["actor_id"]),
                        kind=DayInterruptionKind(str(item["kind"])),
                        target_id=str(item["target_id"]),
                        accepted_at=float(item["accepted_at"]),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise DayInterruptionApplicationServiceError(
                    "Runtime daytime interruption request is malformed."
                ) from exc
        return tuple(requests)

    def reconcile_requests_after_state_change(self) -> tuple[str, ...]:
        """Remove accepted interruption requests whose actors are no longer live."""
        raw = self.state.metadata.get(self.REQUESTS_KEY, [])
        if not raw:
            if self.state.metadata.get(self.PENDING_KEY) and self.state.phase_state.phase == GamePhase.DAY:
                self.state.metadata.pop(self.PENDING_KEY, None)
            return ()

        requests = self._load_requests()
        live_requests = []
        cancelled_ids: list[str] = []
        for request in requests:
            actor = self.state.players.get(request.actor_id)
            if actor is None or not actor.alive or not actor.in_game:
                cancelled_ids.append(request.request_id)
            else:
                live_requests.append(request)

        if cancelled_ids:
            self.state.metadata[self.REQUESTS_KEY] = [
                self._request_dict(item) for item in live_requests
            ]
            if live_requests:
                self.state.metadata[self.PENDING_KEY] = True
            else:
                self.state.metadata.pop(self.REQUESTS_KEY, None)
                self.state.metadata.pop(self.PENDING_KEY, None)

        return tuple(cancelled_ids)

    def register_request(self, request: DayInterruptionRequest) -> None:
        """Register one accepted King/SB activation for the current day."""
        self._require_day()

        if self.state.metadata.get(self.RESOLVED_KEY):
            raise DayInterruptionApplicationServiceError(
                "The daytime interruption has already been resolved."
            )

        requests = list(self._load_requests())
        if any(existing.request_id == request.request_id for existing in requests):
            raise DayInterruptionApplicationServiceError(
                f"Daytime interruption request '{request.request_id}' is already registered."
            )

        actor = self.state.players.get(request.actor_id)
        target = self.state.players.get(request.target_id)
        if actor is None or target is None:
            raise DayInterruptionApplicationServiceError(
                "Daytime interruption references an unknown player."
            )
        if not actor.alive or not actor.in_game:
            raise DayInterruptionApplicationServiceError(
                "The daytime interruption actor must be alive and in the game."
            )
        if not target.alive or not target.in_game:
            raise DayInterruptionApplicationServiceError(
                "The daytime interruption target must be alive and in the game."
            )

        requests.append(request)
        self.state.metadata[self.REQUESTS_KEY] = [
            self._request_dict(item) for item in requests
        ]
        self.state.metadata[self.PENDING_KEY] = True

    def _build_death_players(self) -> dict[str, DeathResolutionPlayer]:
        return {
            player_id: DeathResolutionPlayer(
                player_id=player.player_id,
                alive=player.alive,
                in_game=player.in_game,
                seat=player.seat,
                current_role=player.current_role,
                original_role=player.original_role,
                current_alignment=player.current_alignment,
                team=player.team,
                statuses=(deepcopy(player.statuses) if isinstance(player.statuses, dict) else {}),
                powers=(deepcopy(player.powers) if isinstance(player.powers, dict) else {}),
                role_history=(deepcopy(player.role_history) if isinstance(player.role_history, list) else []),
                action_history=(deepcopy(player.action_history) if isinstance(player.action_history, list) else []),
                death_info=deepcopy(player.death_info),
            )
            for player_id, player in self.state.players.items()
        }

    def _apply_death_resolution(self, result: Any) -> None:
        for player_id, resolved_player in result.updated_players.items():
            runtime_player = self.state.players.get(player_id)
            if runtime_player is None:
                raise DayInterruptionApplicationServiceError(
                    f"Death resolution returned unknown player '{player_id}'."
                )
            runtime_player.alive = resolved_player.alive
            runtime_player.in_game = resolved_player.in_game
            runtime_player.current_role = resolved_player.current_role
            runtime_player.original_role = resolved_player.original_role
            runtime_player.current_alignment = resolved_player.current_alignment
            runtime_player.team = resolved_player.team
            runtime_player.statuses = deepcopy(resolved_player.statuses)
            runtime_player.powers = deepcopy(resolved_player.powers)
            runtime_player.role_history = deepcopy(resolved_player.role_history)
            runtime_player.action_history = deepcopy(resolved_player.action_history)
            runtime_player.death_info = deepcopy(resolved_player.death_info)

    def _transform_king(self, king_id: str, round_number: int) -> None:
        king = self.state.players.get(king_id)
        if king is None:
            raise DayInterruptionApplicationServiceError(
                f"King '{king_id}' does not exist."
            )
        if not king.alive or not king.in_game:
            raise DayInterruptionApplicationServiceError(
                "King must still be alive when the King activation resolves."
            )

        king.current_role = "normal_villager"
        king.current_alignment = "VILLAGER"
        king.team = "VILLAGER"
        king.powers = {}
        king.statuses = {}
        history = list(king.role_history or [])
        history.append({"role": "normal_villager", "source": "KING_ACTIVATION"})
        king.role_history = history

        self.persistence.record_player_transformed(
            state=self.state,
            player_id=king_id,
            actor_id=king_id,
            data={
                "from_role": "king",
                "to_role": "normal_villager",
                "source": "KING_ACTIVATION",
                "round_number": round_number,
            },
        )

    def _clear_day_vote(self) -> None:
        voting_state = self.state.day_vote_state
        voting_state.round_number = None
        voting_state.active_stage = None
        voting_state.top_group_ids = ()
        voting_state.final_candidate_ids = ()
        voting_state.tie_break_candidate_ids = ()
        voting_state.lawyer_protected_id = None
        voting_state.pollster_selected_ids = None
        voting_state.survivor_id = None

    def _apply_resolution(self, resolution: DayInterruptionResolution) -> None:
        if resolution.requires_god_decision:
            self.state.metadata[self.PENDING_KEY] = True
            self.persistence.append_event(
                state=self.state,
                event_type=DAY_INTERRUPTION_GOD_DECISION_REQUIRED,
                data={
                    "request_ids": list(
                        next(
                            effect["request_ids"]
                            for effect in resolution.effects
                            if effect.get("effect_type") == "DAY_INTERRUPTION_GOD_DECISION_REQUIRED"
                        )
                    ),
                    "round_number": self.state.phase_state.round_number,
                },
            )
            return

        if not resolution.day_should_end:
            return

        request = next(
            request
            for request in self._load_requests()
            if request.request_id == resolution.winning_request_id
        )

        queue = DeathQueue()
        if request.kind == DayInterruptionKind.KING:
            queue.enqueue(
                create_king_elimination_event(
                    victim_id=request.target_id,
                    king_id=request.actor_id,
                    metadata={
                        "game_id": self.state.game_id,
                        "round_number": self.state.phase_state.round_number,
                    },
                )
            )
        elif request.kind == DayInterruptionKind.SUICIDE_BOMBER:
            target = self.state.players.get(request.target_id)
            if target is None:
                raise DayInterruptionApplicationServiceError(
                    f"Suicide Bomber target '{request.target_id}' does not exist."
                )

            target_role = target.current_role
            target_protected_last_night = bool(
                isinstance(target.statuses, dict)
                and target.statuses.get("protected_last_night")
            )
            target_immune = target_role in {"king", "joker"} or target_protected_last_night

            bomber_death, target_death = create_suicide_bomber_event(
                bomber_id=request.actor_id,
                target_id=request.target_id,
                metadata={
                    "game_id": self.state.game_id,
                    "round_number": self.state.phase_state.round_number,
                    "target_immune": target_immune,
                    "target_immune_reason": (
                        "KING_OR_JOKER" if target_role in {"king", "joker"}
                        else "PROTECTED_LAST_NIGHT" if target_protected_last_night
                        else None
                    ),
                },
            )
            queue.enqueue(bomber_death)
            if not target_immune:
                queue.enqueue(target_death)
        else:
            raise DayInterruptionApplicationServiceError(
                f"Unsupported daytime interruption kind '{request.kind.value}'."
            )

        death_result = self.death_resolver.resolve(
            queue=queue,
            players=self._build_death_players(),
        )
        self._apply_death_resolution(death_result)
        record_round_deaths(
            self.state,
            round_number=self.state.phase_state.round_number,
            deaths=[
                {
                    "player_id": death.victim_id,
                    "alignment": (
                        death_result.updated_players[death.victim_id].current_alignment
                        or "UNKNOWN"
                    ),
                    "role": death_result.updated_players[death.victim_id].current_role,
                    "cause": death.cause.value,
                    "phase": "DAY",
                }
                for death in death_result.finalized_deaths
            ],
        )

        for death in death_result.finalized_deaths:
            victim = self.state.players[death.victim_id]
            self.persistence.record_player_killed(
                state=self.state,
                player_id=death.victim_id,
                death_info=victim.death_info or {},
                actor_id=death.primary_source_id,
            )

        if request.kind == DayInterruptionKind.KING:
            self._transform_king(
                king_id=request.actor_id,
                round_number=self.state.phase_state.round_number,
            )
            self.persistence.append_event(
                state=self.state,
                event_type=KING_ACTIVATED,
                actor_id=request.actor_id,
                target_id=request.target_id,
                data={
                    "request_id": request.request_id,
                    "public_reveal": True,
                    "revealed_role": "king",
                },
            )
        else:
            self.persistence.append_event(
                state=self.state,
                event_type=SB_ACTIVATED,
                actor_id=request.actor_id,
                target_id=request.target_id,
                data={
                    "request_id": request.request_id,
                    "public_countdown_start": 7,
                    "public_countdown_end": 0,
                },
            )

        self._clear_day_vote()
        self.persistence.append_event(
            state=self.state,
            event_type=DAY_INTERRUPTION_RESOLVED,
            actor_id=request.actor_id,
            target_id=request.target_id,
            data={
                "request_id": request.request_id,
                "kind": request.kind.value,
                "cancelled_request_ids": list(resolution.cancelled_request_ids),
            },
        )
        if resolution.cancelled_request_ids:
            self.persistence.append_event(
                state=self.state,
                event_type=DAY_INTERRUPTION_CANCELLED,
                data={
                    "request_ids": list(resolution.cancelled_request_ids),
                    "winning_request_id": request.request_id,
                },
            )
        self.state.metadata.pop(self.REQUESTS_KEY, None)
        self.state.metadata.pop(self.PENDING_KEY, None)
        self.state.metadata[self.RESOLVED_KEY] = {
            "round_number": self.state.phase_state.round_number,
            "request_id": request.request_id,
            "kind": request.kind.value,
        }

        # King/Suicide Bomber interruptions end the current day and move the
        # game into Night. Victory is deliberately NOT evaluated here: the
        # canonical victory boundary is the dedicated Morning/Victory Check
        # phase, after all chained death effects have settled.
        game_service = GameApplicationService(
            session=self.session,
            state=self.state,
        )
        game_service.start_night()

    def resolve_pending(self) -> DayInterruptionApplicationResponse:
        """Resolve currently registered interruptions using first-accepted rules.

        Runtime state is transactional at this application boundary. If any
        death, transformation, persistence event, or phase transition fails,
        the in-memory game is restored to the exact state it had when this
        operation began. Database transaction ownership remains with the
        caller, matching the rest of the application services.
        """
        self._require_day()
        runtime_snapshot = snapshot_runtime_state(self.state)
        try:
            self.reconcile_requests_after_state_change()
            requests = self._load_requests()
            if not requests:
                raise DayInterruptionApplicationServiceError(
                    "No live daytime interruption request remains to resolve."
                )
            resolution = self.resolver.resolve(requests)
            self._apply_resolution(resolution)
            return DayInterruptionApplicationResponse(
                resolution=resolution,
                phase=self.state.phase_state.phase,
            )
        except Exception:
            restore_runtime_state(self.state, runtime_snapshot)
            raise

    def resolve_with_god_decision(
        self,
        winning_request_id: str,
    ) -> DayInterruptionApplicationResponse:
        """Apply God's explicit choice for a genuinely simultaneous activation.

        The complete God-decision application is atomic for runtime state.
        Database commit/rollback remains owned by the caller.
        """
        self._require_day()
        runtime_snapshot = snapshot_runtime_state(self.state)
        try:
            self.reconcile_requests_after_state_change()
            requests = self._load_requests()
            if not requests:
                raise DayInterruptionApplicationServiceError(
                    "No live daytime interruption request remains to resolve."
                )
            resolution = self.resolver.apply_god_decision(
                requests=requests,
                winning_request_id=winning_request_id,
            )
            self._apply_resolution(resolution)
            return DayInterruptionApplicationResponse(
                resolution=resolution,
                phase=self.state.phase_state.phase,
            )
        except Exception:
            restore_runtime_state(self.state, runtime_snapshot)
            raise
