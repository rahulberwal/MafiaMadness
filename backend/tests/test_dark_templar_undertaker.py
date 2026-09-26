from app.engine.game_orchestrator import GameOrchestrator
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState


def _state(round_number: int, players: dict[str, RuntimePlayerState]) -> RuntimeGameState:
    return RuntimeGameState(
        game_id="game-transformations",
        room_code="TRANS1",
        phase_state=PhaseState(
            phase=GamePhase.VICTORY_CHECK,
            round_number=round_number,
        ),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
        players=players,
    )


def _player(player_id: str, role: str, *, alive: bool = True) -> RuntimePlayerState:
    return RuntimePlayerState(
        player_id=player_id,
        display_name=player_id,
        seat=1,
        alive=alive,
        in_game=True,
        original_role=role,
        current_role=role,
        original_alignment="MAFIA" if role == "dark_templar" else "VILLAGER",
        current_alignment="MAFIA" if role == "dark_templar" else "VILLAGER",
        team="GROUP_MAFIA" if role == "dark_templar" else "VILLAGER",
        powers={},
        statuses={},
        role_history=[{"role": role, "source": "INITIAL_ASSIGNMENT"}],
    )


def test_dark_templar_surviving_through_round_five_transforms_at_round_six_day():
    state = _state(5, {"dt": _player("dt", "dark_templar")})

    transition = GameOrchestrator(state).start_next_day()

    player = state.players["dt"]
    assert transition.new_phase == GamePhase.DAY
    assert transition.new_round_number == 6
    assert player.alive is True
    assert player.current_role == "suicide_bomber"
    assert player.current_alignment == "MAFIA"
    assert player.team == "GROUP_MAFIA"
    assert player.powers == {
        "suicide_bomber": {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": "ONCE",
            "uses_remaining": 1,
        }
    }
    assert player.role_history[-1]["source"] == "DARK_TEMPLAR_SURVIVAL"


def test_dark_templar_does_not_transform_if_dead_before_round_six():
    state = _state(5, {"dt": _player("dt", "dark_templar", alive=False)})

    GameOrchestrator(state).start_next_day()

    player = state.players["dt"]
    assert player.alive is False
    assert player.current_role == "dark_templar"
    assert player.powers == {}


def test_dark_templar_does_not_transform_on_round_five():
    state = _state(4, {"dt": _player("dt", "dark_templar")})

    GameOrchestrator(state).start_next_day()

    player = state.players["dt"]
    assert state.phase_state.round_number == 5
    assert player.current_role == "dark_templar"


def test_undertaker_returns_as_normal_villager_on_third_round_boundary():
    state = _state(
        2,
        {
            "undertaker": RuntimePlayerState(
                player_id="undertaker",
                display_name="Undertaker",
                seat=1,
                alive=False,
                in_game=True,
                original_role="undertaker",
                current_role="undertaker",
                original_alignment="VILLAGER",
                current_alignment="VILLAGER",
                team="VILLAGER",
                powers={"delayed_resurrection": {"enabled": True}},
                statuses={"undertaker_return_round": 5},
                role_history=[{"role": "undertaker", "source": "INITIAL_ASSIGNMENT"}],
            )
        },
    )

    transition = GameOrchestrator(state).start_next_day()

    player = state.players["undertaker"]
    assert transition.new_round_number == 3
    assert player.alive is False
    assert player.current_role == "undertaker"

    # The scheduled return is Round death + 3, so Round 5 is the return boundary.
    state.phase_state = PhaseState(phase=GamePhase.VICTORY_CHECK, round_number=4)
    transition = GameOrchestrator(state).start_next_day()

    assert transition.new_round_number == 5
    assert player.alive is True
    assert player.current_role == "normal_villager"
    assert player.current_alignment == "VILLAGER"
    assert player.team == "VILLAGER"
    assert player.powers == {}
    assert player.statuses["undertaker_return_used"] is True
    assert player.role_history[-1] == {
        "role": "normal_villager",
        "source": "UNDERTAKER_RETURN",
    }
