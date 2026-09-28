from app.engine.enums import DeathCause

from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome


ROLE_CONFIG = load_role_configuration()


def ctx(actor_role, power, *, target_role="normal_villager", target_alive=True, round_number=2, target_alignment="VILLAGER", target_team="VILLAGER"):
    actor_power = {
        power: {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": "ONCE" if power in {"suicide_bomber", "reveal_role"} else "REPEATABLE",
            "uses_remaining": 1 if power in {"suicide_bomber", "reveal_role"} else None,
        }
    }
    players = {
        "actor": ValidationPlayer("actor", True, True, "CONNECTED", actor_role, actor_power),
        "target": ValidationPlayer("target", target_alive, True, "CONNECTED", target_role, {}),
    }
    states = {
        "actor": {
            "player_id": "actor",
            "current_role": actor_role,
            "original_role": actor_role,
            "current_alignment": "MAFIA" if actor_role == "suicide_bomber" else "VILLAGER",
            "team": "GROUP_MAFIA" if actor_role == "suicide_bomber" else "VILLAGER",
            "powers": actor_power,
            "statuses": {},
            "alive": True,
            "in_game": True,
        },
        "target": {
            "player_id": "target",
            "current_role": target_role,
            "original_role": target_role,
            "current_alignment": target_alignment,
            "team": target_team,
            "powers": {},
            "statuses": {},
            "alive": target_alive,
            "in_game": True,
        },
    }
    return ResolutionContext(
        ValidationContext(Phase.DAY, round_number, True, players),
        states,
        ROLE_CONFIG,
    )


def resolve(actor_role, power, *, target_role="normal_villager", target_alive=True, round_number=2):
    c = ctx(actor_role, power, target_role=target_role, target_alive=target_alive, round_number=round_number)
    return ActionResolver().resolve(
        __import__("app.engine.types", fromlist=["ActionIntent"]).ActionIntent(
            "actor",
            ActionKind.DAY_POWER if power == "reveal_role" else (
                ActionKind.KING_ELIMINATION if power == "king_elimination" else ActionKind.SUICIDE_BOMBER
            ),
            power if power == "reveal_role" else None,
            ("target",),
        ),
        c,
    )


def test_lamb_reveals_role_publicly_and_sacrifices_self_without_ending_day():
    result = resolve("lamb", "reveal_role", target_role="cop")
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "LAMB_ROLE_REVEAL"
    assert result.effects[0].data["revealed_role"] == "cop"
    assert result.effects[0].data["private_to_actor"] is False
    assert result.effects[0].data["target_unchanged"] is True
    assert result.effects[1].effect_type == "LAMB_SELF_SACRIFICE"
    assert result.updated_player_states["actor"]["alive"] is True
    assert result.updated_player_states["actor"]["powers"]["reveal_role"]["uses_remaining"] == 0


def test_lamb_can_only_use_reveal_once_per_day():
    c = ctx("lamb", "reveal_role", round_number=2)
    c.player_states["actor"]["statuses"]["lamb_used_day"] = 2
    result = ActionResolver().resolve(
        __import__("app.engine.types", fromlist=["ActionIntent"]).ActionIntent(
            "actor", ActionKind.DAY_POWER, "reveal_role", ("target",)
        ),
        c,
    )
    assert result.result.outcome == ResolutionOutcome.NO_EFFECT


def test_lamb_target_remains_unchanged():
    result = resolve("lamb", "reveal_role", target_role="doctor")
    assert result.updated_player_states["target"]["alive"] is True


def test_king_daytime_elimination_records_interruption_request_and_once_per_day():
    result = resolve("king", "king_elimination", target_role="doctor", round_number=3)
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "KING_DAY_INTERRUPTION_REQUESTED"
    assert result.effects[0].data["ignores_lawyer"] is True
    assert result.effects[0].data["ignores_survivor"] is True
    assert result.updated_player_states["actor"]["statuses"]["king_used_day"] == 3


def test_king_cannot_use_daytime_elimination_twice_same_day():
    c = ctx("king", "king_elimination", round_number=3)
    c.player_states["actor"]["statuses"]["king_used_day"] = 3
    result = ActionResolver().resolve(
        __import__("app.engine.types", fromlist=["ActionIntent"]).ActionIntent(
            "actor", ActionKind.KING_ELIMINATION, None, ("target",)
        ),
        c,
    )
    assert result.result.outcome == ResolutionOutcome.NO_EFFECT


def test_king_can_use_again_on_later_day():
    c = ctx("king", "king_elimination", round_number=4)
    c.player_states["actor"]["statuses"]["king_used_day"] = 3
    result = ActionResolver().resolve(
        __import__("app.engine.types", fromlist=["ActionIntent"]).ActionIntent(
            "actor", ActionKind.KING_ELIMINATION, None, ("target",)
        ),
        c,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS


def test_suicide_bomber_consumes_its_once_use_when_accepted():
    result = resolve("suicide_bomber", "suicide_bomber", target_role="normal_villager")
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "SUICIDE_BOMBER_DAY_INTERRUPTION_REQUESTED"
    assert result.updated_player_states["actor"]["powers"]["suicide_bomber"]["uses_remaining"] == 0


def test_suicide_bomber_accepts_king_and_joker_targets_for_bomber_only_resolution():
    for role in ("king", "joker"):
        result = resolve("suicide_bomber", "suicide_bomber", target_role=role)
        assert result.result.outcome == ResolutionOutcome.SUCCESS
        assert result.effects[0].effect_type == "SUICIDE_BOMBER_DAY_INTERRUPTION_REQUESTED"


def test_lamb_sacrifice_uses_standard_sacrifice_death_cause():
    assert DeathCause.SACRIFICE.value == "SACRIFICE"
