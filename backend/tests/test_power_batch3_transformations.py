
from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def make_context(
    actor_role,
    actor_power,
    *,
    target_role="normal_villager",
    target_alignment="VILLAGER",
    target_team="VILLAGER",
    target_alive=True,
):
    power = actor_power
    players = {
        "actor": ValidationPlayer(
            player_id="actor", alive=True, in_game=True,
            connection_state="CONNECTED", current_role=actor_role,
            powers={actor_power: {
                "enabled": True, "kind": "ACTIVE",
                "usage": "REPEATABLE", "uses_remaining": None,
            }},
        ),
        "target": ValidationPlayer(
            player_id="target", alive=target_alive, in_game=True,
            connection_state="CONNECTED", current_role=target_role,
            powers={},
        ),
    }
    states = {
        "actor": {
            "current_role": actor_role,
            "original_role": actor_role,
            "current_alignment": "VILLAGER",
            "team": "VILLAGER",
            "powers": players["actor"].powers,
            "role_history": [],
        },
        "target": {
            "current_role": target_role,
            "original_role": target_role,
            "current_alignment": target_alignment,
            "team": target_team,
            "powers": {},
            "alive": target_alive,
            "death_info": {"cause": "NIGHT_KILL"} if not target_alive else None,
            "role_history": [],
        },
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.DAY if power == "resurrect" else Phase.NIGHT, round_number=1,
            round_zero_powers_enabled=False, players=players,
        ),
        player_states=states,
        role_config=load_role_configuration(),
    )


def do_resolve(power, role, **kwargs):
    ctx = make_context(role, power, **kwargs)
    return ActionResolver().resolve(
        ActionIntent(
            actor_id="actor",
            action_kind=ActionKind.DAY_POWER if power == "resurrect" else ActionKind.NIGHT_POWER,
            power_id=power,
            target_ids=() if power == "fake_role_reveal" else ("target",),
        ),
        ctx,
    )


def test_witch_resurrects_dead_target():
    result = do_resolve(
        "resurrect", "witch", target_role="cop", target_alive=False,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "RESURRECT"
    assert result.updated_player_states["target"]["alive"] is True
    assert result.updated_player_states["target"]["death_info"] is None


def test_doppelganger_copies_dead_villager_role():
    ctx = make_context("doppelganger", "copy_dead_villager", target_role="cop", target_alive=False)
    ctx.player_states["actor"]["action_history"] = [{"round_number": 1, "actor_id": "actor", "power_id": "check_alignment"}]
    ctx.player_states["target"]["action_history"] = [{"round_number": 1, "actor_id": "target", "power_id": "save", "target_ids": ["actor"]}]
    result = ActionResolver().resolve(
        ActionIntent(actor_id="actor", action_kind=ActionKind.NIGHT_POWER, power_id="copy_dead_villager", target_ids=("target",)),
        ctx,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.updated_player_states["actor"]["current_role"] == "cop"
    assert result.updated_player_states["actor"]["current_alignment"] == "VILLAGER"
    assert result.effects[0].data["copied_role"] == "cop"
    history = result.updated_player_states["actor"]["action_history"]
    assert history[0]["actor_id"] == "actor"
    assert history[1]["actor_id"] == "target"


def test_shapeshifter_copies_dead_group_mafia_role():
    result = do_resolve(
        "copy_dead_group_mafia", "shapeshifter",
        target_role="godfather", target_alignment="MAFIA",
        target_team="GROUP_MAFIA", target_alive=False,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.updated_player_states["actor"]["current_role"] == "godfather"


def test_thorne_defers_role_copy_until_living_target_is_successfully_killed():
    result = do_resolve(
        "copy_target_role", "thorne",
        target_role="king", target_alignment="VILLAGER",
        target_team="VILLAGER", target_alive=True,
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.updated_player_states["actor"]["current_role"] == "thorne"
    assert result.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert result.effects[1].effect_type == "THORNE_COPY_ON_SUCCESS"


def test_dead_villager_copy_rejects_non_villager():
    result = do_resolve(
        "copy_dead_villager", "doppelganger",
        target_role="godfather", target_alignment="MAFIA",
        target_team="GROUP_MAFIA", target_alive=False,
    )
    assert result.result.outcome == ResolutionOutcome.INVALID


def test_dead_group_mafia_copy_rejects_villager():
    result = do_resolve(
        "copy_dead_group_mafia", "shapeshifter",
        target_role="cop", target_alignment="VILLAGER",
        target_team="VILLAGER", target_alive=False,
    )
    assert result.result.outcome == ResolutionOutcome.INVALID


def test_fake_role_reveal_requires_an_included_setup_role_choice():
    result = ActionResolver().resolve(
        ActionIntent(
            actor_id="actor",
            action_kind=ActionKind.NIGHT_POWER,
            power_id="fake_role_reveal",
            target_ids=(),
            metadata={"fake_role_id": "cop"},
        ),
        make_context("imposter", "fake_role_reveal", target_role="cop"),
    )
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "FAKE_ROLE_REVEAL"
    assert result.effects[0].data["fake_role_id"] == "cop"
