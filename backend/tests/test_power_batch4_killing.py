from app.config.role_models import RoleConfiguration
from app.engine.action_resolution import ResolutionContext, _resolve_night_power
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def make_context(power_id: str, role: str) -> ResolutionContext:
    players = {
        "actor": {
            "current_role": role,
            "current_alignment": "VILLAGER" if role != "joker_hunter" else "MAFIA",
            "team": "VILLAGER" if role != "joker_hunter" else "MAFIA_OUTSIDER",
            "powers": {
                power_id: {
                    "kind": "ACTIVE",
                    "usage": "REPEATABLE",
                    "uses_remaining": None,
                    "enabled": True,
                }
            },
        },
        "target": {
            "current_role": "joker" if power_id == "kill_joker" else "normal_villager",
            "current_alignment": "VILLAGER",
            "team": "VILLAGER",
            "powers": {},
        },
    }
    validation_players = {
        "actor": ValidationPlayer(
            player_id="actor",
            alive=True,
            in_game=True,
            connection_state="CONNECTED",
            current_role=role,
            powers=players["actor"]["powers"],
        ),
        "target": ValidationPlayer(
            player_id="target",
            alive=True,
            in_game=True,
            connection_state="CONNECTED",
            current_role=players["target"]["current_role"],
            powers={},
        ),
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT,
            round_number=1,
            round_zero_powers_enabled=False,
            players=validation_players,
        ),
        player_states=players,
    )


def resolve(power_id: str, role: str):
    context = make_context(power_id, role)
    intent = ActionIntent(
        actor_id="actor",
        action_kind=ActionKind.NIGHT_POWER,
        power_id=power_id,
        target_ids=("target",),
    )
    return _resolve_night_power(intent, context)


def test_jack_kill_creates_direct_night_kill_effect():
    resolution = resolve("jack_kill", "jack")
    assert resolution.result.outcome is ResolutionOutcome.SUCCESS
    assert resolution.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert resolution.effects[0].data["killer_power_id"] == "jack_kill"


def test_sergeant_kill_creates_direct_night_kill_effect():
    resolution = resolve("sergeant_kill", "sergeant")
    assert resolution.result.outcome is ResolutionOutcome.SUCCESS
    assert resolution.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert resolution.effects[0].data["killer_power_id"] == "sergeant_kill"


def test_crusader_kill_creates_direct_night_kill_effect():
    resolution = resolve("crusader_kill", "crusader")
    assert resolution.result.outcome is ResolutionOutcome.SUCCESS
    assert resolution.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert resolution.effects[0].data["killer_power_id"] == "crusader_kill"


def test_joker_hunter_kill_targets_joker_and_creates_kill_effect():
    resolution = resolve("kill_joker", "joker_hunter")
    assert resolution.result.outcome is ResolutionOutcome.SUCCESS
    assert resolution.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert resolution.effects[0].data["killer_power_id"] == "kill_joker"
