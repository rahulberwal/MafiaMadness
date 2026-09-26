from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def _context(chosen_role="cop"):
    powers = {
        "fake_role_reveal": {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": "REPEATABLE",
            "uses_remaining": None,
        }
    }
    players = {
        "imposter": ValidationPlayer(
            player_id="imposter", alive=True, in_game=True,
            connection_state="CONNECTED", current_role="imposter",
            powers=powers,
        ),
        "cop": ValidationPlayer(
            player_id="cop", alive=True, in_game=True,
            connection_state="CONNECTED", current_role="cop", powers={}
        ),
        "doctor": ValidationPlayer(
            player_id="doctor", alive=True, in_game=True,
            connection_state="CONNECTED", current_role="doctor", powers={}
        ),
    }
    states = {
        "imposter": {
            "current_role": "imposter", "original_role": "imposter",
            "current_alignment": "MAFIA", "team": "GROUP_MAFIA",
            "powers": powers, "statuses": {}, "role_history": [],
        },
        "cop": {
            "current_role": "cop", "original_role": "cop",
            "current_alignment": "VILLAGER", "team": "VILLAGER",
            "powers": {}, "statuses": {}, "role_history": [],
        },
        "doctor": {
            "current_role": "doctor", "original_role": "doctor",
            "current_alignment": "VILLAGER", "team": "VILLAGER",
            "powers": {}, "statuses": {}, "role_history": [],
        },
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT, round_number=1,
            round_zero_powers_enabled=False, players=players,
        ),
        player_states=states,
        role_config=load_role_configuration(),
    )


def _intent(role="cop"):
    return ActionIntent(
        actor_id="imposter",
        action_kind=ActionKind.NIGHT_POWER,
        power_id="fake_role_reveal",
        target_ids=(),
        metadata={"fake_role_id": role},
    )


def test_imposter_selects_role_from_setup_and_stores_only_fake_identity():
    result = ActionResolver().resolve(_intent("cop"), _context())
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    imposter = result.updated_player_states["imposter"]
    assert imposter["current_role"] == "imposter"
    assert imposter["statuses"]["imposter_fake_role"] == "cop"
    assert "cop" not in imposter["powers"]
    assert result.effects[0].data["fake_role_id"] == "cop"


def test_imposter_cannot_choose_role_not_in_setup():
    result = ActionResolver().resolve(_intent("dark_templar"), _context())
    assert result.result.outcome == ResolutionOutcome.INVALID
    assert "not included in the game setup" in result.result.message


def test_imposter_fake_role_is_visible_to_lamb_reveal_but_diva_sees_true_role():
    context = _context()
    context.player_states["imposter"]["statuses"] = {"imposter_fake_role": "cop"}
    context.player_states["cop"]["current_role"] = "lamb"
    context.player_states["cop"]["powers"] = {
        "reveal_role": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}
    }
    context.validation_context.players["cop"] = ValidationPlayer(
        player_id="cop", alive=True, in_game=True,
        connection_state="CONNECTED", current_role="lamb", powers={
            "reveal_role": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}
        },
    )
    reveal = ActionResolver().resolve(
        ActionIntent("cop", ActionKind.NIGHT_POWER, "reveal_role", ("imposter",)),
        context,
    )
    assert reveal.result.outcome == ResolutionOutcome.SUCCESS
    assert reveal.result.message == "Role: cop."

    diva_players = dict(context.validation_context.players)
    diva_players["cop"] = ValidationPlayer(
        player_id="cop", alive=True, in_game=True,
        connection_state="CONNECTED", current_role="diva", powers={
            "inspect_true_role": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}
        },
    )
    context.player_states["cop"]["current_role"] = "diva"
    context.player_states["cop"]["powers"] = {
        "inspect_true_role": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}
    }
    diva_context = ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT, round_number=1,
            round_zero_powers_enabled=False, players=diva_players,
        ),
        player_states=context.player_states,
        role_config=context.role_config,
    )
    true_role = ActionResolver().resolve(
        ActionIntent("cop", ActionKind.NIGHT_POWER, "inspect_true_role", ("imposter",)),
        diva_context,
    )
    assert true_role.result.outcome == ResolutionOutcome.SUCCESS
    assert true_role.result.message == "True Role: imposter."
