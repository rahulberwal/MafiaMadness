from app.engine.action_resolution import ActionResolution, ResolutionEffect
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ResolutionResult
from app.services.night_resolution_service import NightResolutionService


def player(pid, role, team, seat, *, alive=True, powers=None):
    return RuntimePlayerState(
        player_id=pid, display_name=pid, seat=seat, alive=alive, in_game=True,
        original_role=role, current_role=role,
        original_alignment="MAFIA" if team == "GROUP_MAFIA" else "VILLAGER",
        current_alignment="MAFIA" if team == "GROUP_MAFIA" else "VILLAGER",
        team=team, statuses={}, powers=powers or {}, role_history=[], action_history=[],
    )


def state_with(*players):
    state = RuntimeGameState(
        game_id="batch6", room_code="B60001", phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended", ruleset_version="1", role_config_version="1", mode_version="1",
    )
    state.players = {p.player_id: p for p in players}
    return state


def test_granny_group_mafia_sacrifice_is_pending_until_group_vote_is_resolved():
    state = state_with(
        player("granny", "granny", "VILLAGER", 1),
        player("mafia1", "godfather", "GROUP_MAFIA", 2),
        player("mafia2", "framer", "GROUP_MAFIA", 3),
        player("victim", "normal_villager", "VILLAGER", 4),
    )
    action = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS, actor_id="mafia1",
            action_kind=ActionKind.GROUP_MAFIA_KILL, power_id="group_mafia_kill",
            target_ids=("granny",), successful_targets=("granny",), blocked_targets=(),
            message="Group Mafia attack accepted.",
        ),
        effects=(ResolutionEffect(
            effect_type="GROUP_MAFIA_KILL_ATTEMPT", actor_id="mafia1", target_ids=("granny",),
            data={"killer_power_id": "group_mafia_kill"},
        ),),
    )
    result = NightResolutionService(state).resolve((action,))
    assert any(d.victim_id == "granny" for d in result.finalized_deaths)
    pending = state.metadata["granny_sacrifice_pending"]
    assert pending["resolved"] is False
    assert set(pending["eligible_ids"]) == {"mafia1", "mafia2"}
    assert state.players["mafia1"].alive is True
    assert state.players["mafia2"].alive is True

    pending["votes"] = {"mafia1": "mafia2", "mafia2": "mafia2"}
    deaths = NightResolutionService(state).resolve_granny_sacrifice("mafia2")
    assert tuple(d.victim_id for d in deaths) == ("mafia2",)
    assert state.players["mafia2"].alive is False
    assert state.metadata["granny_sacrifice_pending"]["resolved"] is True


def test_doppelganger_copy_transfers_copied_power_ownership_from_dead_original():
    from app.engine.action_resolution import ActionResolver, ResolutionContext
    from app.engine.action_validation import ValidationContext, ValidationPlayer
    from app.config import load_role_configuration
    from app.engine.types import ActionIntent

    players = {
        "doppel": ValidationPlayer(
            player_id="doppel", alive=True, in_game=True, connection_state="CONNECTED",
            current_role="doppelganger",
            powers={"copy_dead_villager": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
        ),
        "cop": ValidationPlayer(
            player_id="cop", alive=False, in_game=True, connection_state="CONNECTED",
            current_role="cop", powers={"check_alignment": {"enabled": True, "kind": "ACTIVE"}},
        ),
    }
    states = {
        "doppel": {"current_role": "doppelganger", "original_role": "doppelganger", "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": players["doppel"].powers, "role_history": [], "statuses": {}, "action_history": []},
        "cop": {"current_role": "cop", "original_role": "cop", "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": players["cop"].powers, "alive": False, "death_info": {"cause": "NIGHT_KILL"}, "role_history": [], "statuses": {}, "action_history": []},
    }
    context = ResolutionContext(
        validation_context=ValidationContext(phase=Phase.NIGHT, round_number=1, round_zero_powers_enabled=False, players=players),
        player_states=states, role_config=load_role_configuration(),
    )
    resolution = ActionResolver().resolve(ActionIntent(
        actor_id="doppel", action_kind=ActionKind.NIGHT_POWER, power_id="copy_dead_villager", target_ids=("cop",),
    ), context)
    assert resolution.result.outcome == ResolutionOutcome.SUCCESS
    assert resolution.updated_player_states["cop"]["powers"] == {}
    assert resolution.effects[0].data["ownership_transfer"] is True
    assert resolution.effects[0].data["stolen_power_ids"] == ["check_alignment"]

    state = state_with(
        player("doppel", "doppelganger", "VILLAGER", 1, powers={"copy_dead_villager": {"enabled": True}}),
        player("cop", "cop", "VILLAGER", 2, alive=False, powers={}),
    )
    NightResolutionService(state).resolve((resolution,))
    assert state.metadata["role_power_ownership"]["cop"]["owner_player_id"] == "doppel"

def test_witch_resurrection_does_not_restore_stolen_doppelganger_power():
    state = state_with(
        player("cop", "cop", "VILLAGER", 1, alive=False, powers={}),
        player("witch", "witch", "VILLAGER", 2, powers={"resurrect": {"enabled": True}}),
    )
    state.metadata["role_power_ownership"] = {
        "cop": {"owner_player_id": "doppel", "role_id": "cop", "power_ids": ["check_alignment"]}
    }
    action = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS, actor_id="witch", action_kind=ActionKind.DAY_POWER,
            power_id="resurrect", target_ids=("cop",), successful_targets=("cop",),
            blocked_targets=(), message="Resurrection accepted.",
        ),
        effects=(ResolutionEffect(effect_type="RESURRECT", actor_id="witch", target_ids=("cop",), data={"newest_seat": True}),),
        updated_player_states={"cop": {"alive": True, "death_info": None, "powers": {"check_alignment": {"enabled": True}}}},
    )
    NightResolutionService(state)._apply_action_resolution_states((action,))
    NightResolutionService(state)._apply_non_death_effects((action,))
    assert state.players["cop"].alive is True
    assert "check_alignment" not in (state.players["cop"].powers or {})
