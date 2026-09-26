from app.engine.action_resolution import ActionResolution, ResolutionEffect, ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer, validate_action
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent, ResolutionResult
from app.services.night_resolution_service import NightResolutionService


def _role_config():
    from app.config.loader import load_role_configuration
    return load_role_configuration()


def test_corruptor_can_submit_king_exception_attempt_for_generic_consumption():
    intent = ActionIntent("actor", ActionKind.NIGHT_POWER, "corrupt", ("target",))
    context = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=1,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "corruptor",
                {"corrupt": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
            ),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "king", {}),
        },
    )
    result = validate_action(intent, context, _role_config())
    assert result.valid is True
    assert result.reason is None


def test_corruptor_king_exception_consumes_power_without_revealing_failure():
    helper_context = ValidationContext(
        phase=GamePhase.NIGHT, round_number=1, round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer("actor", True, True, "CONNECTED", "corruptor", {"corrupt": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "king", {}),
        },
    )
    context = ResolutionContext(
        validation_context=helper_context,
        player_states={
            "actor": {"current_role": "corruptor", "original_role": "corruptor", "current_alignment": "MAFIA", "team": "GROUP_MAFIA", "powers": {"corrupt": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}, "statuses": {}},
            "target": {"current_role": "king", "original_role": "king", "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": {}, "statuses": {}, "alive": True},
        },
        role_config=_role_config(),
    )
    result = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "corrupt", ("target",)), context)
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.result.message == "Power consumed."
    assert result.result.successful_targets == ()
    assert result.result.blocked_targets == ()
    assert result.effects == ()
    assert result.updated_player_states["actor"]["powers"]["corrupt"]["uses_remaining"] == 0
    assert "corrupt_target_id" not in result.updated_player_states["actor"]["statuses"]
    assert result.updated_player_states["target"]["statuses"] == {}


def test_assassin_cannot_target_group_mafia():
    intent = ActionIntent("actor", ActionKind.NIGHT_POWER, "assassin_kill", ("target",))
    context = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=1,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "assassin",
                {"assassin_kill": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
            ),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "godfather", {}),
        },
    )
    result = validate_action(intent, context, _role_config())
    assert result.valid is False
    assert "Group Mafia" in (result.reason or "")


def _state(killer_role: str):
    return RuntimeGameState(
        game_id="g",
        room_code="KING1",
        phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended",
        ruleset_version="1.2.0",
        role_config_version="1.0.0",
        mode_version="1.0.0",
        players={
            "killer": RuntimePlayerState(
                "killer", "Killer", 1,
                current_role=killer_role,
                current_alignment="VILLAGER" if killer_role in {"jack", "sergeant"} else "MAFIA",
                team="VILLAGER" if killer_role in {"jack", "sergeant"} else "GROUP_MAFIA",
            ),
            "target": RuntimePlayerState(
                "target", "King", 2,
                current_role="king",
                current_alignment="VILLAGER",
                team="VILLAGER",
            ),
        },
    )


def _resolution(power_id: str, effect_type: str):
    return ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="killer",
            action_kind=ActionKind.NIGHT_POWER,
            power_id=power_id,
            target_ids=("target",),
            successful_targets=("target",),
            blocked_targets=(),
            message="accepted",
        ),
        effects=(
            ResolutionEffect(
                effect_type=effect_type,
                actor_id="killer",
                target_ids=("target",),
                data={"killer_power_id": power_id},
            ),
        ),
    )


def test_king_is_immune_to_group_mafia_night_kill():
    state = _state("godfather")
    NightResolutionService(state).resolve(
        (_resolution("group_mafia_kill", "GROUP_MAFIA_KILL_ATTEMPT"),)
    )
    assert state.players["target"].alive is True


def test_king_is_immune_to_assassin_night_kill():
    state = _state("assassin")
    NightResolutionService(state).resolve(
        (_resolution("assassin_kill", "NIGHT_KILL_ATTEMPT"),)
    )
    assert state.players["target"].alive is True


def test_jack_can_kill_king_at_night():
    state = _state("jack")
    NightResolutionService(state).resolve(
        (_resolution("jack_kill", "NIGHT_KILL_ATTEMPT"),)
    )
    assert state.players["target"].alive is False


def test_sergeant_can_kill_king_at_night():
    state = _state("sergeant")
    NightResolutionService(state).resolve(
        (_resolution("sergeant_kill", "NIGHT_KILL_ATTEMPT"),)
    )
    assert state.players["target"].alive is False


def test_alcoholic_cannot_target_same_player_on_consecutive_nights():
    intent = ActionIntent("actor", ActionKind.NIGHT_POWER, "role_block", ("target",))
    context = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=2,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "alcoholic",
                {"role_block": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}},
                action_history=[{
                    "round_number": 1,
                    "phase": "NIGHT",
                    "power_id": "role_block",
                    "target_ids": ["target"],
                }],
            ),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "doctor", {}),
        },
    )
    result = validate_action(intent, context, _role_config())
    assert result.valid is False
    assert "consecutive nights" in (result.reason or "")


def test_alcoholic_can_target_different_player_after_targeting_previous_night():
    intent = ActionIntent("actor", ActionKind.NIGHT_POWER, "role_block", ("other",))
    context = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=2,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "alcoholic",
                {"role_block": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}},
                action_history=[{
                    "round_number": 1,
                    "phase": "NIGHT",
                    "power_id": "role_block",
                    "target_ids": ["target"],
                }],
            ),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "doctor", {}),
            "other": ValidationPlayer("other", True, True, "CONNECTED", "cop", {}),
        },
    )
    result = validate_action(intent, context, _role_config())
    assert result.valid is True


def test_joker_target_restriction_is_hidden_for_direct_killers():
    for power_id, role in (
        ("jack_kill", "jack"),
        ("sergeant_kill", "sergeant"),
        ("crusader_kill", "crusader"),
        ("assassin_kill", "assassin"),
        ("gun_kill", "normal_villager"),
    ):
        intent = ActionIntent("actor", ActionKind.NIGHT_POWER, power_id, ("joker",))
        context = ValidationContext(
            phase=GamePhase.NIGHT,
            round_number=1,
            round_zero_powers_enabled=True,
            players={
                "actor": ValidationPlayer(
                    "actor", True, True, "CONNECTED", role,
                    {power_id: {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}},
                ),
                "joker": ValidationPlayer("joker", True, True, "CONNECTED", "joker", {}),
            },
        )
        result = validate_action(intent, context, _role_config())
        assert result.valid is False
        assert result.hidden_target_restriction is True
        assert "Joker" not in (result.reason or "")


def test_hidden_brainwash_target_consumes_one_time_power_without_effect():
    validation = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=1,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "brainwasher",
                {"brainwash": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
            ),
            "target": ValidationPlayer("target", True, True, "CONNECTED", "cop", {}),
        },
    )
    context = ResolutionContext(
        validation_context=validation,
        player_states={
            "actor": {"current_role": "brainwasher", "powers": {"brainwash": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}, "statuses": {}},
            "target": {"current_role": "cop", "powers": {}, "statuses": {}},
        },
        role_config=_role_config(),
    )
    result = ActionResolver().resolve(
        ActionIntent("actor", ActionKind.NIGHT_POWER, "brainwash", ("target",)),
        context,
    )
    assert result.result.outcome == ResolutionOutcome.NO_EFFECT
    assert result.effects == ()
    assert result.updated_player_states["actor"]["powers"]["brainwash"]["uses_remaining"] == 0
    assert result.updated_player_states["target"]["powers"] == {}


def test_hidden_joker_target_consumes_one_time_assassin_kill_without_kill_effect():
    validation = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=1,
        round_zero_powers_enabled=True,
        players={
            "actor": ValidationPlayer(
                "actor", True, True, "CONNECTED", "assassin",
                {"assassin_kill": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
            ),
            "joker": ValidationPlayer("joker", True, True, "CONNECTED", "joker", {}),
        },
    )
    context = ResolutionContext(
        validation_context=validation,
        player_states={
            "actor": {"current_role": "assassin", "powers": {"assassin_kill": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}, "statuses": {}},
            "joker": {"current_role": "joker", "powers": {}, "statuses": {}, "alive": True},
        },
        role_config=_role_config(),
    )
    result = ActionResolver().resolve(
        ActionIntent("actor", ActionKind.NIGHT_POWER, "assassin_kill", ("joker",)),
        context,
    )
    assert result.result.outcome == ResolutionOutcome.NO_EFFECT
    assert result.effects == ()
    assert result.updated_player_states["actor"]["powers"]["assassin_kill"]["uses_remaining"] == 0
