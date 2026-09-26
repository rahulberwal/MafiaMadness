from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest

from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.game_state import (
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.role_assignment import AssignedRole
from app.engine.role_initialization import initialize_role_state
from app.config import load_power_configuration, load_role_configuration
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


def test_round_zero_day_validation_context_disables_powers():
    state = make_state(
        phase=GamePhase.DAY,
        round_number=0,
    )

    context = _build_validation_context(state)

    assert context.phase == Phase.DAY
    assert context.round_number == 0
    assert context.round_zero_powers_enabled is False


def test_round_zero_night_validation_context_allows_powers():
    state = make_state(
        phase=GamePhase.NIGHT,
        round_number=0,
    )

    context = _build_validation_context(state)

    assert context.phase == Phase.NIGHT
    assert context.round_number == 0
    assert context.round_zero_powers_enabled is True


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

def test_night_power_submission_is_deferred_until_resolve_night():
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    state = make_state(phase=GamePhase.NIGHT, round_number=1)
    initial = initialize_role_state(
        AssignedRole(player_id="p1", role_id="assassin"),
        role_config,
        power_config,
    )
    state.players["p1"].current_role = initial.current_role
    state.players["p1"].original_role = initial.original_role
    state.players["p1"].current_alignment = initial.current_alignment
    state.players["p1"].original_alignment = initial.original_alignment
    state.players["p1"].team = initial.team
    state.players["p1"].powers = initial.powers
    state.players["p1"].powers["assassin_kill"]["usage"] = "ONCE"
    state.players["p1"].powers["assassin_kill"]["uses_remaining"] = 1
    state.players["p1"].statuses = dict(initial.statuses)

    service = GameService(
        session=MagicMock(),
        role_config=role_config,
        power_config=power_config,
    )
    service.persistence = MagicMock()
    persisted = MagicMock()
    persisted.id = "night-action-1"
    service.persistence.record_action_submitted.return_value = persisted

    intent = ActionIntent(
        actor_id="p1",
        action_kind=ActionKind.NIGHT_POWER,
        power_id="assassin_kill",
        target_ids=("p2",),
    )
    response = service.submit_action(state=state, intent=intent, role_config=role_config)

    assert response.result.outcome == ResolutionOutcome.SUCCESS
    assert response.result.message == "Action submitted. It will resolve when God resolves Night."
    assert state.players["p1"].powers["assassin_kill"]["uses_remaining"] == 1
    assert state.players["p2"].alive is True
    assert persisted.result["outcome"] == "SUCCESS"
    assert persisted.result["action_kind"] == "NIGHT_POWER"
    assert persisted.result["target_ids"] == ["p2"]


def test_hidden_brainwash_target_is_accepted_without_role_leak():
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    state = make_state(phase=GamePhase.NIGHT)
    initial = initialize_role_state(
        AssignedRole(player_id="p1", role_id="brainwasher"), role_config, power_config
    )
    target = initialize_role_state(
        AssignedRole(player_id="p2", role_id="cop"), role_config, power_config
    )
    state.players["p1"].current_role = initial.current_role
    state.players["p1"].original_role = initial.original_role
    state.players["p1"].current_alignment = initial.current_alignment
    state.players["p1"].team = initial.team
    state.players["p1"].powers = initial.powers
    state.players["p2"].current_role = target.current_role
    state.players["p2"].original_role = target.original_role
    state.players["p2"].current_alignment = target.current_alignment
    state.players["p2"].team = target.team
    state.players["p2"].powers = target.powers

    service = GameService(MagicMock(), role_config, power_config)
    service.persistence = MagicMock()
    persisted = MagicMock()
    persisted.id = "hidden-action"
    service.persistence.record_action_submitted.return_value = persisted

    response = service.submit_action(
        state,
        ActionIntent("p1", ActionKind.NIGHT_POWER, "brainwash", ("p2",)),
        role_config=role_config,
    )
    assert response.result.outcome == ResolutionOutcome.SUCCESS
    assert response.result.message == "Action submitted. It will resolve when God resolves Night."
    assert persisted.result["message"] == response.result.message


def test_lamb_day_power_submission_applies_sacrifice_death_without_api_error():
    role_config = load_role_configuration()
    power_config = load_power_configuration()
    state = make_state(phase=GamePhase.DAY, round_number=1)

    lamb = initialize_role_state(
        AssignedRole(player_id="p1", role_id="lamb"),
        role_config,
        power_config,
    )
    target = initialize_role_state(
        AssignedRole(player_id="p2", role_id="cop"),
        role_config,
        power_config,
    )

    for player_id, initial in (("p1", lamb), ("p2", target)):
        player = state.players[player_id]
        player.current_role = initial.current_role
        player.original_role = initial.original_role
        player.current_alignment = initial.current_alignment
        player.original_alignment = initial.original_alignment
        player.team = initial.team
        player.powers = initial.powers
        player.statuses = initial.statuses

    service = GameService(
        session=MagicMock(),
        role_config=role_config,
        power_config=power_config,
    )
    service.persistence = MagicMock()
    persisted = MagicMock()
    persisted.id = "lamb-action"
    service.persistence.record_action_submitted.return_value = persisted

    response = service.submit_action(
        state=state,
        intent=ActionIntent(
            "p1",
            ActionKind.DAY_POWER,
            "reveal_role",
            ("p2",),
        ),
        role_config=role_config,
    )

    assert response.result.outcome == ResolutionOutcome.SUCCESS
    assert [effect.effect_type for effect in response.effects] == [
        "LAMB_ROLE_REVEAL",
        "LAMB_SELF_SACRIFICE",
    ]
    assert state.players["p1"].alive is False
    assert state.players["p1"].death_info["cause"] == "SACRIFICE"
    assert state.players["p2"].alive is True
