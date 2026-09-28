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


def make_power_resolution(
    *,
    power_id: str,
    actor_id: str,
    target_ids: tuple[str, ...],
) -> ActionResolution:
    return ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id=actor_id,
            action_kind=ActionKind.NIGHT_POWER,
            power_id=power_id,
            target_ids=target_ids,
            successful_targets=target_ids,
            blocked_targets=(),
            message="test",
        ),
        effects=(
            ResolutionEffect(
                effect_type="POWER_EXECUTED",
                actor_id=actor_id,
                target_ids=target_ids,
                data={"power_id": power_id},
            ),
        ),
    )


def make_solo_kill_resolution(
    *,
    actor_id: str = "p1",
    target_id: str = "p2",
    power_id: str = "jack_kill",
) -> ActionResolution:
    return ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id=actor_id,
            action_kind=ActionKind.NIGHT_POWER,
            power_id=power_id,
            target_ids=(target_id,),
            successful_targets=(target_id,),
            blocked_targets=(),
            message="test",
        ),
        effects=(
            ResolutionEffect(
                effect_type="NIGHT_KILL_ATTEMPT",
                actor_id=actor_id,
                target_ids=(target_id,),
                data={"killer_power_id": power_id},
            ),
        ),
    )


def add_player(state: RuntimeGameState, player_id: str, role: str) -> None:
    state.players[player_id] = RuntimePlayerState(
        player_id=player_id,
        display_name=player_id,
        seat=len(state.players) + 1,
        current_role=role,
        current_alignment="VILLAGER",
        team="VILLAGER",
        powers={},
    )


def test_doctor_protection_prevents_solo_night_kill():
    state = make_state()
    add_player(state, "p3", "doctor")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="protect",
                actor_id="p3",
                target_ids=("p2",),
            ),
            make_solo_kill_resolution(),
        )
    )

    assert result.finalized_deaths == ()
    assert state.players["p2"].alive is True
    assert state.players["p2"].statuses["protected_last_night"] is True


def test_protection_marker_is_created_for_each_supported_save_power():
    for power_id in ("protect", "save", "save_once", "bodyguard_protect"):
        state = make_state()
        add_player(state, "p3", "doctor" if power_id == "protect" else "bodyguard")
        service = NightResolutionService(state)
        result = service.resolve((
            make_power_resolution(power_id=power_id, actor_id="p3", target_ids=("p2",)),
        ))
        assert result.finalized_deaths == ()
        assert state.players["p2"].statuses["protected_last_night"] is True


def test_bodyguard_stops_solo_killer_and_bleeds():
    state = make_state()
    add_player(state, "p3", "bodyguard")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="bodyguard_protect",
                actor_id="p3",
                target_ids=("p2",),
            ),
            make_solo_kill_resolution(),
        )
    )

    assert {death.victim_id for death in result.finalized_deaths} == {"p1"}
    assert state.players["p2"].alive is True
    assert state.players["p3"].alive is True
    assert state.players["p3"].statuses["bodyguard_bleeding"] is True
    notifications = state.players["p3"].statuses["private_notifications"]
    assert notifications[-1]["type"] == "BODYGUARD_BLEEDING"
    assert notifications[-1]["message"] == "You are bleeding."


def test_bodyguard_does_not_kill_group_mafia_attacker():
    state = make_state()
    add_player(state, "p3", "bodyguard")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="bodyguard_protect",
                actor_id="p3",
                target_ids=("p2",),
            ),
            ActionResolution(
                result=ResolutionResult(
                    outcome=ResolutionOutcome.SUCCESS,
                    actor_id="p1",
                    action_kind=ActionKind.GROUP_MAFIA_KILL,
                    power_id="group_mafia_kill",
                    target_ids=("p2",),
                    successful_targets=("p2",),
                    blocked_targets=(),
                    message="test",
                ),
                effects=(
                    ResolutionEffect(
                        effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                        actor_id="p1",
                        target_ids=("p2",),
                        data={"killer_power_id": "group_mafia_kill"},
                    ),
                ),
            ),
        )
    )

    assert result.finalized_deaths == ()
    assert state.players["p1"].alive is True
    assert state.players["p2"].alive is True
    assert "bodyguard_bleeding" in (state.players["p3"].statuses or {})


def test_lucky_guard_stops_solo_killer_without_bleeding():
    state = make_state()
    add_player(state, "p3", "lucky_guard")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="lucky_protect",
                actor_id="p3",
                target_ids=("p2",),
            ),
            make_solo_kill_resolution(),
        )
    )

    assert {death.victim_id for death in result.finalized_deaths} == {"p1", "p3"}
    assert state.players["p2"].alive is True
    assert state.players["p3"].alive is False
    assert "bodyguard_bleeding" not in (state.players["p3"].statuses or {})


def test_role_block_prevents_blocked_players_night_kill():
    state = make_state()
    add_player(state, "p3", "alcoholic")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="role_block",
                actor_id="p3",
                target_ids=("p1",),
            ),
            make_solo_kill_resolution(),
        )
    )

    assert result.finalized_deaths == ()
    assert state.players["p2"].alive is True


def test_bus_driver_redirects_kill_target():
    state = make_state()
    add_player(state, "p3", "bus_driver")
    add_player(state, "p4", "normal_villager")
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="redirect",
                actor_id="p3",
                target_ids=("p2", "p4"),
            ),
            make_solo_kill_resolution(target_id="p2"),
        )
    )

    assert [death.victim_id for death in result.finalized_deaths] == ["p4"]
    assert state.players["p2"].alive is True
    assert state.players["p4"].alive is False


def test_bleeding_bodyguard_dies_next_night_without_save():
    state = make_state()
    add_player(state, "p3", "bodyguard")
    state.players["p3"].statuses = {"bodyguard_bleeding": True}
    service = NightResolutionService(state)

    result = service.resolve()

    assert [death.victim_id for death in result.finalized_deaths] == ["p3"]
    assert state.players["p3"].alive is False


def test_bleeding_bodyguard_is_saved_by_next_night_protection():
    state = make_state()
    add_player(state, "p3", "bodyguard")
    add_player(state, "p4", "doctor")
    state.players["p3"].statuses = {"bodyguard_bleeding": True}
    service = NightResolutionService(state)

    result = service.resolve(
        (
            make_power_resolution(
                power_id="protect",
                actor_id="p4",
                target_ids=("p3",),
            ),
        )
    )

    assert result.finalized_deaths == ()
    assert state.players["p3"].alive is True
    assert "bodyguard_bleeding" not in (state.players["p3"].statuses or {})


def test_night_resolution_restores_runtime_state_when_late_effect_fails():
    state = make_state()
    service = NightResolutionService(state)

    resolutions = (
        make_resolution(
            effect_type="GROUP_MAFIA_KILL_ATTEMPT",
        ),
        make_resolution(
            effect_type="RESURRECT",
            target_id="missing-player",
        ),
    )

    with __import__("pytest").raises(NightResolutionServiceError):
        service.resolve(resolutions)

    # The kill was applied before the malformed resurrection was detected;
    # transactional runtime handling must restore the complete pre-resolution state.
    assert state.players["p2"].alive is True
    assert state.players["p2"].death_info is None


def test_blocked_one_time_power_consumption_is_preserved():
    state = make_state()
    add_player(state, "p3", "alcoholic")
    state.players["p1"].powers = {
        "inspect_true_role": {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": "ONCE",
            "uses_remaining": 1,
        }
    }
    blocked_action = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="p1",
            action_kind=ActionKind.NIGHT_POWER,
            power_id="inspect_true_role",
            target_ids=("p2",),
            successful_targets=("p2",),
            blocked_targets=(),
            message="Power consumed.",
        ),
        effects=(
            ResolutionEffect(
                effect_type="POWER_EXECUTED",
                actor_id="p1",
                target_ids=("p2",),
                data={"power_id": "inspect_true_role"},
            ),
        ),
        updated_player_states={
            "p1": {"powers": {"inspect_true_role": {
                "enabled": True,
                "kind": "ACTIVE",
                "usage": "ONCE",
                "uses_remaining": 0,
            }}},
        },
    )
    blocker = make_power_resolution(
        power_id="role_block",
        actor_id="p3",
        target_ids=("p1",),
    )

    result = NightResolutionService(state).resolve((blocked_action, blocker))

    assert result.finalized_deaths == ()
    assert state.players["p1"].powers["inspect_true_role"]["uses_remaining"] == 0
