
from app.config import load_power_configuration, load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def make_context(actor_role: str, actor_power: str, *, target_role="normal_villager",
                 target_alignment="VILLAGER", target_alive=True):
    players = {
        "actor": ValidationPlayer(
            player_id="actor",
            alive=True,
            in_game=True,
            connection_state="CONNECTED",
            current_role=actor_role,
            powers={
                actor_power: {
                    "enabled": True,
                    "kind": "ACTIVE",
                    "usage": "REPEATABLE",
                    "uses_remaining": None,
                }
            },
        ),
        "target": ValidationPlayer(
            player_id="target",
            alive=target_alive,
            in_game=True,
            connection_state="CONNECTED",
            current_role=target_role,
            powers={},
        ),
    }
    player_states = {
        "actor": {
            "current_role": actor_role,
            "original_role": actor_role,
            "current_alignment": "VILLAGER",
            "powers": players["actor"].powers,
        },
        "target": {
            "current_role": target_role,
            "original_role": target_role,
            "current_alignment": target_alignment,
            "powers": {},
        },
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT,
            round_number=1,
            round_zero_powers_enabled=False,
            players=players,
        ),
        player_states=player_states,
        role_config=load_role_configuration(),
    )


def resolve(power, role, *, target="target", target_role="normal_villager",
            target_alignment="VILLAGER", target_alive=True):
    context = make_context(
        role,
        power,
        target_role=target_role,
        target_alignment=target_alignment,
        target_alive=target_alive,
    )
    intent = ActionIntent(
        actor_id="actor",
        action_kind=ActionKind.NIGHT_POWER,
        power_id=power,
        target_ids=() if power == "dead_role_request" else (target,),
    )
    return ActionResolver().resolve(intent, context)


def test_inspect_true_role_returns_private_true_role():
    result = resolve("inspect_true_role", "diva", target_role="king")
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert "True Role: king." == result.result.message
    assert result.effects[0].data["private_to_actor"] is True
    assert result.effects[0].data["value"] == "king"


def test_check_alignment_returns_private_alignment():
    result = resolve(
        "check_alignment", "cop",
        target_role="godfather", target_alignment="MAFIA",
    )
    assert result.result.message == "Alignment: NOT MAFIA."
    assert result.effects[0].data["private_to_actor"] is True


def test_reveal_role_returns_current_role_to_actor():
    result = resolve("reveal_role", "lamb", target_role="king")
    assert result.result.message == "Role: king."
    assert result.effects[0].data["value"] == "king"


def test_inspect_dead_role_allows_dead_target_and_returns_role():
    result = resolve(
        "inspect_dead_role", "coroner",
        target_role="cop", target_alive=False,
    )
    assert result.result.message == "Role: cop."
    assert result.effects[0].data["private_to_actor"] is True


def test_force_role_reveal_marks_effect_as_public():
    result = resolve("force_role_reveal", "hypnotist", target_role="doctor")
    assert result.result.message == "Role reveal forced for the target's next qualifying statement."
    assert result.effects[0].effect_type == "HYPNOTIST_REVEAL_PENDING"
    assert result.effects[0].data["private_to_actor"] is False


def test_information_power_consumes_once_power():
    players = make_context("hypnotist", "force_role_reveal").player_states
    players["actor"]["powers"]["force_role_reveal"]["usage"] = "ONCE"
    players["actor"]["powers"]["force_role_reveal"]["uses_remaining"] = 1
    context = make_context("hypnotist", "force_role_reveal")
    context = ResolutionContext(
        validation_context=context.validation_context,
        player_states=players,
        role_config=context.role_config,
    )
    result = ActionResolver().resolve(
        ActionIntent(
            actor_id="actor",
            action_kind=ActionKind.NIGHT_POWER,
            power_id="force_role_reveal",
            target_ids=("target",),
        ),
        context,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.updated_player_states["actor"]["powers"]["force_role_reveal"]["uses_remaining"] == 0
