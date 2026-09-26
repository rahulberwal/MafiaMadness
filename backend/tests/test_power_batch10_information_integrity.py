from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def make_context(actor_role: str, actor_power: str, *, target_role="normal_villager",
                 target_alignment="VILLAGER", target_statuses=None, round_number=1):
    players = {
        "actor": ValidationPlayer(
            player_id="actor", alive=True, in_game=True, connection_state="CONNECTED",
            current_role=actor_role,
            powers={actor_power: {"enabled": True, "kind": "ACTIVE",
                                  "usage": "REPEATABLE", "uses_remaining": None}},
        ),
        "target": ValidationPlayer(
            player_id="target", alive=True, in_game=True, connection_state="CONNECTED",
            current_role=target_role, powers={},
        ),
    }
    states = {
        "actor": {"current_role": actor_role, "original_role": actor_role,
                  "current_alignment": "MAFIA", "powers": players["actor"].powers,
                  "statuses": {}},
        "target": {"current_role": target_role, "original_role": target_role,
                   "current_alignment": target_alignment, "powers": {},
                   "statuses": target_statuses or {}},
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT, round_number=round_number,
            round_zero_powers_enabled=False, players=players,
        ),
        player_states=states, role_config=load_role_configuration(),
    )


def resolve(context, power, target="target"):
    return ActionResolver().resolve(ActionIntent(
        actor_id="actor", action_kind=ActionKind.NIGHT_POWER,
        power_id=power, target_ids=(target,),
    ), context)


def test_diva_true_role_uses_current_role_not_original_role():
    context = make_context("diva", "inspect_true_role", target_role="imposter")
    context.player_states["target"]["original_role"] = "normal_villager"
    result = resolve(context, "inspect_true_role")
    assert result.result.message == "True Role: imposter."


def test_godfather_appears_not_mafia_to_alignment_check():
    context = make_context("cop", "check_alignment", target_role="godfather",
                           target_alignment="MAFIA")
    result = resolve(context, "check_alignment")
    assert result.result.message == "Alignment: NOT MAFIA."
    assert context.player_states["target"]["statuses"]["checked_mafia"] is False


def test_framer_makes_non_mafia_alignment_check_mafia_and_marks_result():
    context = make_context("cop", "check_alignment",
                           target_role="doctor", target_alignment="VILLAGER",
                           target_statuses={"framed": True})
    result = resolve(context, "check_alignment")
    assert result.result.message == "Alignment: MAFIA."
    assert context.player_states["target"]["statuses"]["checked_mafia"] is True


def test_framer_does_not_change_already_mafia_target_result():
    context = make_context("cop", "check_alignment",
                           target_role="godfather", target_alignment="MAFIA",
                           target_statuses={"framed": True})
    result = resolve(context, "check_alignment")
    assert result.result.message == "Alignment: NOT MAFIA."


def test_joker_hunter_check_returns_joker_status_and_ignores_framing():
    context = make_context("joker_hunter", "check_joker",
                           target_role="joker", target_alignment="VILLAGER",
                           target_statuses={"framed": True})
    result = resolve(context, "check_joker")
    assert result.result.message == "Joker Status: JOKER."


def test_joker_hunter_cannot_check_and_kill_in_same_night():
    context = make_context("joker_hunter", "check_joker",
                           target_role="joker")
    first = resolve(context, "check_joker")
    assert first.result.outcome == ResolutionOutcome.SUCCESS
    context.player_states.clear()
    context.player_states.update(first.updated_player_states)
    context.player_states["actor"]["powers"]["kill_joker"] = {
        "enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE",
        "uses_remaining": None,
    }
    context.validation_context.players["actor"].powers["kill_joker"] = (
        context.player_states["actor"]["powers"]["kill_joker"]
    )
    second = resolve(context, "kill_joker")
    assert second.result.outcome == ResolutionOutcome.NO_EFFECT
    assert "either the Joker check or the kill" in (second.result.message or "")


def test_kill_joker_is_configured_as_one_time_power():
    from app.config.loader import load_power_configuration
    config = load_power_configuration()
    assert config.powers["kill_joker"].usage.value == "ONCE"
