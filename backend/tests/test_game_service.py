from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest

from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent, ResolutionResult
from app.services.game_service import (
    GameActionResponse,
    GameService,
    GameServiceError,
    _build_resolution_player_states,
    _build_validation_context,
)


def make_state(
    *,
    phase: GamePhase = GamePhase.DAY,
    round_number: int = 1,
) -> RuntimeGameState:
    """Create a minimal runtime game state for service tests."""

    state = RuntimeGameState(
        game_id="game-service-test",
        room_code="SERV1",
        phase_state=PhaseState(
            phase=phase,
            round_number=round_number,
        ),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    state.players["p1"] = RuntimePlayerState(
        player_id="p1",
        display_name="Player 1",
        seat=1,
        alive=True,
        in_game=True,
        current_role="normal_villager",
        current_alignment="VILLAGER",
        team="VILLAGER",
        powers={},
    )

    state.players["p2"] = RuntimePlayerState(
        player_id="p2",
        display_name="Player 2",
        seat=2,
        alive=True,
        in_game=True,
        current_role="normal_villager",
        current_alignment="VILLAGER",
        team="VILLAGER",
        powers={},
    )

    return state


def make_intent(
    *,
    actor_id: str = "p1",
    target_id: str = "p2",
) -> ActionIntent:
    """Create a simple day-vote intent."""

    return ActionIntent(
        actor_id=actor_id,
        action_kind=ActionKind.DAY_VOTE,
        target_ids=(target_id,),
    )


def make_result(
    intent: ActionIntent,
    *,
    outcome: ResolutionOutcome = ResolutionOutcome.SUCCESS,
    message: str = "Test resolution.",
) -> ResolutionResult:
    """Create a deterministic resolution result for fake-resolver tests."""

    successful_targets = (
        intent.target_ids
        if outcome == ResolutionOutcome.SUCCESS
        else ()
    )

    return ResolutionResult(
        outcome=outcome,
        actor_id=intent.actor_id,
        action_kind=intent.action_kind,
        power_id=intent.power_id,
        target_ids=intent.target_ids,
        successful_targets=successful_targets,
        blocked_targets=(),
        message=message,
    )


@dataclass(frozen=True)
class FakeEffect:
    """Minimal fake resolution effect."""

    effect_type: str = "TEST_EFFECT"


@dataclass(frozen=True)
class FakeResolution:
    """Minimal ActionResolution-compatible object."""

    result: ResolutionResult
    effects: tuple[FakeEffect, ...] = ()
    updated_player_states: dict | None = None


class FakeResolver:
    """Controlled resolver used to isolate GameService behavior."""

    def __init__(self, resolution: FakeResolution) -> None:
        self.resolution = resolution
        self.calls: list[tuple[ActionIntent, object]] = []

    def resolve(
        self,
        intent: ActionIntent,
        context: object,
    ) -> FakeResolution:
        self.calls.append((intent, context))
        return self.resolution


def make_service(
    resolver: FakeResolver,
) -> GameService:
    """Create a GameService with mocked persistence."""

    service = GameService(
        session=MagicMock(),
        resolver=resolver,
    )

    service.persistence = MagicMock()

    return service


def test_build_validation_context_uses_runtime_players():
    state = make_state(
        phase=GamePhase.NIGHT,
        round_number=2,
    )

    context = _build_validation_context(state)

    assert context.phase == Phase.NIGHT
    assert context.round_number == 2
    assert context.round_zero_powers_enabled is True

    assert set(context.players) == {"p1", "p2"}

    actor = context.players["p1"]

    assert actor.player_id == "p1"
    assert actor.alive is True
    assert actor.in_game is True
    assert actor.current_role == "normal_villager"
    assert actor.powers == {}


def test_round_zero_validation_context_disables_powers():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=0,
    )

    context = _build_validation_context(state)

    assert context.phase == Phase.DAY
    assert context.round_number == 0
    assert context.round_zero_powers_enabled is False


def test_build_resolution_player_states_copies_runtime_state():
    state = make_state()

    state.players["p1"].powers = {
        "example_power": {
            "usage": "ONCE",
            "uses_remaining": 1,
        }
    }

    player_states = _build_resolution_player_states(state)

    assert set(player_states) == {"p1", "p2"}
    assert player_states["p1"]["player_id"] == "p1"
    assert player_states["p1"]["current_role"] == "normal_villager"
    assert player_states["p1"]["powers"] == {
        "example_power": {
            "usage": "ONCE",
            "uses_remaining": 1,
        }
    }

    player_states["p1"]["powers"]["example_power"]["uses_remaining"] = 0

    assert (
        state.players["p1"].powers["example_power"]["uses_remaining"]
        == 1
    )


def test_successful_action_is_resolved_and_persisted():
    state = make_state()

    intent = make_intent()

    resolution = FakeResolution(
        result=make_result(intent),
        effects=(FakeEffect(),),
    )

    resolver = FakeResolver(resolution)
    service = make_service(resolver)

    persisted_action = MagicMock()
    persisted_action.id = "action-1"

    service.persistence.record_action_submitted.return_value = (
        persisted_action
    )

    response = service.submit_action(
        state=state,
        intent=intent,
    )

    assert isinstance(response, GameActionResponse)
    assert response.action_id == "action-1"
    assert response.result.outcome == ResolutionOutcome.SUCCESS
    assert len(response.effects) == 1

    assert len(resolver.calls) == 1
    assert resolver.calls[0][0] == intent

    service.persistence.record_action_submitted.assert_called_once()
    service.persistence.update_action_result.assert_called_once()
    service.persistence.synchronize_state.assert_called_once()

    service.session.flush.assert_called()


def test_invalid_action_is_persisted_as_blocked():
    state = make_state()

    intent = make_intent()

    resolution = FakeResolution(
        result=make_result(
            intent,
            outcome=ResolutionOutcome.INVALID,
            message="Invalid test action.",
        )
    )

    resolver = FakeResolver(resolution)
    service = make_service(resolver)

    persisted_action = MagicMock()
    persisted_action.id = "action-invalid"

    service.persistence.record_action_blocked.return_value = (
        persisted_action
    )

    response = service.submit_action(
        state=state,
        intent=intent,
    )

    assert response.action_id == "action-invalid"
    assert response.result.outcome == ResolutionOutcome.INVALID
    assert response.result.message == "Invalid test action."

    service.persistence.record_action_blocked.assert_called_once()
    service.persistence.record_action_submitted.assert_not_called()
    service.persistence.update_action_result.assert_not_called()
    service.persistence.synchronize_state.assert_not_called()


def test_resolver_updated_player_state_is_applied():
    state = make_state()

    intent = make_intent()

    updated_states = {
        "p1": {
            "powers": {
                "example_power": {
                    "usage": "ONCE",
                    "uses_remaining": 0,
                }
            }
        }
    }

    resolution = FakeResolution(
        result=make_result(intent),
        updated_player_states=updated_states,
    )

    resolver = FakeResolver(resolution)
    service = make_service(resolver)

    persisted_action = MagicMock()
    persisted_action.id = "action-2"

    service.persistence.record_action_submitted.return_value = (
        persisted_action
    )

    service.submit_action(
        state=state,
        intent=intent,
    )

    assert state.players["p1"].powers == {
        "example_power": {
            "usage": "ONCE",
            "uses_remaining": 0,
        }
    }


@pytest.mark.parametrize(
    "phase",
    [
        GamePhase.LOBBY,
        GamePhase.ROLE_ASSIGNMENT,
        GamePhase.VICTORY_CHECK,
        GamePhase.PAUSED,
        GamePhase.GAME_OVER,
        GamePhase.CANCELLED,
    ],
)
def test_actions_are_rejected_outside_action_phases(phase):
    state = make_state(
        phase=phase,
        round_number=1,
    )

    resolver = FakeResolver(
        FakeResolution(
            result=make_result(
                make_intent(),
            )
        )
    )

    service = make_service(resolver)

    with pytest.raises(GameServiceError):
        service.submit_action(
            state=state,
            intent=make_intent(),
        )

    assert resolver.calls == []
    service.persistence.record_action_submitted.assert_not_called()
    service.persistence.record_action_blocked.assert_not_called()


def test_service_does_not_commit_transaction():
    state = make_state()

    intent = make_intent()

    resolution = FakeResolution(
        result=make_result(intent),
    )

    resolver = FakeResolver(resolution)
    service = make_service(resolver)

    persisted_action = MagicMock()
    persisted_action.id = "action-3"

    service.persistence.record_action_submitted.return_value = (
        persisted_action
    )

    service.submit_action(
        state=state,
        intent=intent,
    )

    service.session.commit.assert_not_called()
    service.session.rollback.assert_not_called()