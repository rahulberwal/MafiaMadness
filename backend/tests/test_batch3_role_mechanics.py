from types import SimpleNamespace

from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer, validate_action
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.private_information import known_group_mafia_ids_for_assassin
from app.engine.types import ActionIntent


ROLE_CONFIG = load_role_configuration()


def _witch_context(*, phase=Phase.DAY, target_alive=False, target_alignment="VILLAGER", target_role="normal_villager", target_team="VILLAGER"):
    players = {
        "witch": ValidationPlayer(
            "witch", True, True, "CONNECTED", "witch",
            {"resurrect": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
        ),
        "target": ValidationPlayer(
            "target", target_alive, True, "CONNECTED", target_role, {},
        ),
    }
    states = {
        "witch": {
            "current_role": "witch", "original_role": "witch",
            "current_alignment": "VILLAGER", "team": "VILLAGER",
            "powers": players["witch"].powers, "statuses": {},
            "alive": True, "in_game": True, "role_history": [],
        },
        "target": {
            "current_role": target_role, "original_role": target_role,
            "current_alignment": target_alignment, "team": target_team,
            "powers": {}, "statuses": {},
            "alive": target_alive, "in_game": True,
            "death_info": {"cause": "NIGHT_KILL"} if not target_alive else None,
            "role_history": [],
        },
    }
    return ResolutionContext(
        ValidationContext(phase, 1, False, players),
        states,
        ROLE_CONFIG,
    )


def test_witch_resurrection_is_a_day_power_and_revives_dead_villager():
    ctx = _witch_context()
    result = ActionResolver().resolve(
        ActionIntent("witch", ActionKind.DAY_POWER, "resurrect", ("target",)),
        ctx,
    )

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "RESURRECT"
    assert result.updated_player_states["target"]["alive"] is True
    assert result.updated_player_states["target"]["death_info"] is None


def test_witch_cannot_resurrect_during_night():
    ctx = _witch_context(phase=Phase.NIGHT)
    result = ActionResolver().resolve(
        ActionIntent("witch", ActionKind.DAY_POWER, "resurrect", ("target",)),
        ctx,
    )
    assert result.result.outcome == ResolutionOutcome.INVALID
    assert "DAY" in (result.result.message or "")


def test_witch_cannot_resurrect_mafia():
    ctx = _witch_context(target_alignment="MAFIA", target_role="godfather", target_team="GROUP_MAFIA")

    result = ActionResolver().resolve(
        ActionIntent("witch", ActionKind.DAY_POWER, "resurrect", ("target",)),
        ctx,
    )
    assert result.result.outcome == ResolutionOutcome.INVALID
    assert "Mafia" in (result.result.message or "")


def test_assassin_private_roster_contains_only_current_group_mafia_and_excludes_self():
    players = [
        SimpleNamespace(player_id="assassin", in_game=True, team="MAFIA_OUTSIDER"),
        SimpleNamespace(player_id="gf", in_game=True, team="GROUP_MAFIA"),
        SimpleNamespace(player_id="brainwasher", in_game=True, team="GROUP_MAFIA"),
        SimpleNamespace(player_id="dead_mafia", in_game=False, team="GROUP_MAFIA"),
        SimpleNamespace(player_id="cop", in_game=True, team="VILLAGER"),
    ]

    assert known_group_mafia_ids_for_assassin(
        player_id="assassin",
        current_role="assassin",
        players=players,
    ) == ("gf", "brainwasher")


def test_assassin_private_roster_is_empty_for_non_assassin():
    players = [
        SimpleNamespace(player_id="gf", in_game=True, team="GROUP_MAFIA"),
    ]
    assert known_group_mafia_ids_for_assassin(
        player_id="cop",
        current_role="cop",
        players=players,
    ) == ()


def test_lamb_reveal_is_public_and_does_not_change_target():
    players = {
        "lamb": ValidationPlayer(
            "lamb", True, True, "CONNECTED", "lamb",
            {"reveal_role": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}},
        ),
        "target": ValidationPlayer(
            "target", True, True, "CONNECTED", "cop", {},
        ),
    }
    states = {
        "lamb": {
            "current_role": "lamb", "original_role": "lamb",
            "current_alignment": "VILLAGER", "team": "VILLAGER",
            "powers": players["lamb"].powers, "statuses": {},
            "alive": True, "in_game": True, "role_history": [],
        },
        "target": {
            "current_role": "cop", "original_role": "cop",
            "current_alignment": "VILLAGER", "team": "VILLAGER",
            "powers": {}, "statuses": {},
            "alive": True, "in_game": True, "role_history": [],
        },
    }
    ctx = ResolutionContext(
        ValidationContext(Phase.DAY, 2, False, players),
        states,
        ROLE_CONFIG,
    )
    result = ActionResolver().resolve(
        ActionIntent("lamb", ActionKind.DAY_POWER, "reveal_role", ("target",)),
        ctx,
    )

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "LAMB_ROLE_REVEAL"
    assert result.effects[0].data["private_to_actor"] is False
    assert result.effects[0].data["revealed_role"] == "cop"
    assert result.effects[1].effect_type == "LAMB_SELF_SACRIFICE"
    assert result.updated_player_states["target"]["alive"] is True
