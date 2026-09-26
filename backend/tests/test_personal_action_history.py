from copy import deepcopy

from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.player_history import build_action_history_entry
from app.engine.types import ActionIntent


def _state() -> RuntimeGameState:
    return RuntimeGameState(
        game_id="g1",
        room_code="ROOM1",
        phase_state=PhaseState(GamePhase.NIGHT, 2),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
        players={
            "actor": RuntimePlayerState(
                "actor", "Actor", 1,
                current_role="doctor",
                current_alignment="VILLAGER",
                team="VILLAGER",
                powers={"save": {"enabled": True, "usage": "REPEATABLE", "uses_remaining": None}},
                action_history=[
                    {"round_number": 1, "action_kind": "NIGHT_POWER", "power_id": "check_alignment", "actor_id": "actor"}
                ],
            ),
            "dead": RuntimePlayerState(
                "dead", "Dead Doctor", 2,
                alive=False,
                current_role="doctor",
                current_alignment="VILLAGER",
                team="VILLAGER",
                powers={"save": {"enabled": True, "usage": "REPEATABLE", "uses_remaining": None}},
                action_history=[
                    {"round_number": 1, "action_kind": "NIGHT_POWER", "power_id": "save", "actor_id": "dead", "target_ids": ["target"]},
                    {"round_number": 2, "action_kind": "NIGHT_POWER", "power_id": "save", "actor_id": "dead", "target_ids": ["target2"]},
                ],
            ),
            "target": RuntimePlayerState("target", "Target", 3),
            "target2": RuntimePlayerState("Target 2", "Target 2", 4),
        },
    )


def test_history_entry_captures_round_action_and_targets():
    from app.engine.types import ResolutionResult

    result = ResolutionResult(
        outcome=ResolutionOutcome.SUCCESS,
        actor_id="actor",
        action_kind=ActionKind.NIGHT_POWER,
        power_id="save",
        target_ids=("target",),
        successful_targets=("target",),
        message="saved",
    )
    entry = build_action_history_entry(
        actor_id="actor",
        actor_display_name="Actor",
        round_number=3,
        phase="NIGHT",
        result=result,
    )
    assert entry["round_number"] == 3
    assert entry["power_id"] == "save"
    assert entry["target_ids"] == ["target"]
    assert entry["outcome"] == "SUCCESS"


def test_doppelganger_copy_inherits_dead_players_action_history_without_overwriting_own_history():
    state = _state()
    context = ResolutionContext(
        validation_context=type("VC", (), {
            "round_number": 2,
            "phase": type("P", (), {"value": "NIGHT"})(),
            "players": {
                "actor": type("VP", (), {"player_id": "actor", "alive": True, "in_game": True, "current_role": "doppelganger", "powers": {"copy_dead_villager": {"enabled": True, "usage": "ONCE", "uses_remaining": 1}}, "connection_state": "CONNECTED"})(),
                "dead": type("VP", (), {"player_id": "dead", "alive": False, "in_game": True, "current_role": "doctor", "powers": {}, "connection_state": "CONNECTED"})(),
            },
            "round_zero_powers_enabled": True,
        })(),
        player_states={
            player.player_id: {
                "player_id": player.player_id,
                "display_name": player.display_name,
                "alive": player.alive,
                "in_game": player.in_game,
                "current_role": player.current_role,
                "current_alignment": player.current_alignment,
                "team": player.team,
                "powers": deepcopy(player.powers or {}),
                "statuses": deepcopy(player.statuses or {}),
                "role_history": deepcopy(player.role_history or []),
                "action_history": deepcopy(player.action_history or []),
            }
            for player in state.players.values()
        },
        role_config=None,
    )
    # The resolver's copy helper is intentionally tested through the public
    # power path elsewhere; here we verify the state merge primitive directly.
    from app.engine.player_history import merge_inherited_action_history
    actor = context.player_states["actor"]
    target = context.player_states["dead"]
    merge_inherited_action_history(actor, target)
    assert len(actor["action_history"]) == 3
    assert actor["action_history"][0]["actor_id"] == "actor"
    assert actor["action_history"][1]["actor_id"] == "dead"


def test_dead_player_history_remains_available_after_death_state_changes():
    state = _state()
    history_before = deepcopy(state.players["dead"].action_history)
    state.players["dead"].alive = False
    state.players["dead"].death_info = {"cause": "NIGHT_KILL"}
    assert state.players["dead"].action_history == history_before
