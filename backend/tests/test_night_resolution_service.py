from app.engine.action_resolution import (
    ActionResolution,
    ResolutionEffect,
)
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent, ResolutionResult
from app.services.night_resolution_service import (
    NightResolutionService,
    NightResolutionServiceError,
)


def make_state() -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="night-test",
        room_code="NIGHT1",
        phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    state.players["p1"] = RuntimePlayerState(
        player_id="p1",
        display_name="Mafia",
        seat=1,
        current_role="godfather",
        current_alignment="MAFIA",
        team="GROUP_MAFIA",
        powers={},
    )
    state.players["p2"] = RuntimePlayerState(
        player_id="p2",
        display_name="Victim",
        seat=2,
        current_role="normal_villager",
        current_alignment="VILLAGER",
        team="VILLAGER",
        powers={},
    )
    return state


def make_resolution(
    *,
    effect_type: str,
    actor_id: str = "p1",
    target_id: str = "p2",
    data: dict | None = None,
) -> ActionResolution:
    intent = ActionIntent(
        actor_id=actor_id,
        action_kind=ActionKind.NIGHT_POWER,
        power_id="test_power",
        target_ids=(target_id,),
    )
    result = ResolutionResult(
        outcome=ResolutionOutcome.SUCCESS,
        actor_id=actor_id,
        action_kind=ActionKind.NIGHT_POWER,
        power_id="test_power",
        target_ids=(target_id,),
        successful_targets=(target_id,),
        blocked_targets=(),
        message="test",
    )
    return ActionResolution(
        result=result,
        effects=(
            ResolutionEffect(
                effect_type=effect_type,
                actor_id=actor_id,
                target_ids=(target_id,),
                data=data,
            ),
        ),
    )


def test_group_mafia_kill_becomes_night_death_and_updates_runtime_state():
    state = make_state()
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_resolution(
                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
            ),
        )
    )

    assert [death.victim_id for death in result.finalized_deaths] == ["p2"]
    assert state.players["p2"].alive is False
    assert state.players["p2"].death_info["cause"] == "NIGHT_KILL"
    assert result.processed_action_count == 1


def test_multiple_kills_on_same_target_finalize_once():
    state = make_state()
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_resolution(effect_type="GROUP_MAFIA_KILL_ATTEMPT"),
            make_resolution(
                effect_type="NIGHT_KILL_ATTEMPT",
                data={"killer_power_id": "jack_kill"},
            ),
        )
    )

    assert len(result.finalized_deaths) == 1
    death = result.finalized_deaths[0]
    assert death.victim_id == "p2"
    assert "p1" in death.contributing_source_ids


def test_unsupported_effect_does_not_create_death():
    state = make_state()
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_resolution(effect_type="POWER_EXECUTED"),
        )
    )

    assert result.finalized_deaths == ()
    assert state.players["p2"].alive is True
    assert result.processed_action_count == 0


def test_unknown_target_is_rejected():
    state = make_state()
    service = NightResolutionService(state)

    try:
        service.resolve(
            (
                make_resolution(
                    effect_type="NIGHT_KILL_ATTEMPT",
                    target_id="missing",
                ),
            )
        )
    except NightResolutionServiceError as exc:
        assert "unknown target" in str(exc)
    else:
        raise AssertionError("Expected NightResolutionServiceError")


def test_no_actions_is_a_valid_noop():
    state = make_state()
    service = NightResolutionService(state)

    result = service.resolve()

    assert result.finalized_deaths == ()
    assert result.processed_action_count == 0
    assert state.players["p2"].alive is True
