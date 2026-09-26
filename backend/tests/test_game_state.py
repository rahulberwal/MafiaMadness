from app.engine.phase_transition import GamePhase
from app.engine.game_state import (
    DayVoteState,
    GameStateError,
    PhaseState,
    RuntimeGameState,
    RuntimePlayerState,
    add_player,
    get_living_core_players,
    get_living_players,
    mark_player_dead,
    mark_player_left,
    mark_player_resurrected,
    set_phase_state,
    set_starting_core_players,
    validate_runtime_game_state,
)


def make_player(
    player_id: str,
    seat: int,
    *,
    alive: bool = True,
    in_game: bool = True,
    alignment: str = "VILLAGER",
) -> RuntimePlayerState:
    return RuntimePlayerState(
        player_id=player_id,
        display_name=f"Player {player_id}",
        seat=seat,
        alive=alive,
        in_game=in_game,
        original_role="normal_villager",
        current_role="normal_villager",
        original_alignment=alignment,
        current_alignment=alignment,
        team=alignment,
    )


def make_state() -> RuntimeGameState:
    return RuntimeGameState(
        game_id="game-1",
        room_code="ABC123",
        phase_state=PhaseState(
            phase="DAY",
            round_number=0,
        ),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )


def test_day_vote_state_defaults_to_empty():
    state = make_state()

    assert isinstance(state.day_vote_state, DayVoteState)
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.active_stage is None
    assert state.day_vote_state.top_group_ids == ()
    assert state.day_vote_state.final_candidate_ids == ()
    assert state.day_vote_state.tie_break_candidate_ids == ()
    assert state.day_vote_state.lawyer_protected_id is None
    assert state.day_vote_state.pollster_selected_ids is None
    assert state.day_vote_state.survivor_id is None
    assert state.day_vote_state.survivor_replacement_used is False

    print("day_vote_state_defaults_to_empty PASS")


def test_day_vote_state_can_store_voting_context():
    state = make_state()

    state.day_vote_state = DayVoteState(
        round_number=3,
        active_stage="FINAL",
        top_group_ids=("p1", "p2"),
        final_candidate_ids=("p2", "p3"),
        tie_break_candidate_ids=("p2", "p3"),
        lawyer_protected_id="p4",
        pollster_selected_ids=("p2", "p3"),
        survivor_id="p2",
        survivor_replacement_used=True,
    )

    voting = state.day_vote_state

    assert voting.round_number == 3
    assert voting.active_stage == "FINAL"
    assert voting.top_group_ids == ("p1", "p2")
    assert voting.final_candidate_ids == ("p2", "p3")
    assert voting.tie_break_candidate_ids == ("p2", "p3")
    assert voting.lawyer_protected_id == "p4"
    assert voting.pollster_selected_ids == ("p2", "p3")
    assert voting.survivor_id == "p2"
    assert voting.survivor_replacement_used is True

    print("day_vote_state_can_store_voting_context PASS")


def test_add_player():
    state = make_state()

    player = make_player("p1", 1)

    add_player(state, player)

    assert "p1" in state.players
    assert state.players["p1"].seat == 1
    print("add_player PASS")


def test_max_players_enforced():
    state = make_state()

    for index in range(40):
        player = make_player(f"p{index}", index + 1)
        add_player(state, player)

    try:
        add_player(state, make_player("p41", 41))
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("max_players_enforced PASS")


def test_duplicate_player_id_rejected():
    state = make_state()

    add_player(state, make_player("p1", 1))

    try:
        add_player(state, make_player("p1", 2))
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("duplicate_player_id_rejected PASS")


def test_duplicate_seat_rejected():
    state = make_state()

    add_player(state, make_player("p1", 1))

    try:
        add_player(state, make_player("p2", 1))
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("duplicate_seat_rejected PASS")


def test_get_living_players():
    state = make_state()

    add_player(state, make_player("p1", 1))
    add_player(state, make_player("p2", 2))
    add_player(state, make_player("p3", 3, alive=False))
    add_player(state, make_player("p4", 4, alive=False, in_game=False))

    living = get_living_players(state)

    assert [player.player_id for player in living] == ["p1", "p2"]

    print("get_living_players PASS")


def test_get_living_core_players():
    state = make_state()

    add_player(
        state,
        make_player("v1", 1, alignment="VILLAGER"),
    )
    add_player(
        state,
        make_player("m1", 2, alignment="MAFIA"),
    )
    add_player(
        state,
        make_player("n1", 3, alignment="NEUTRAL"),
    )
    add_player(
        state,
        make_player("dead", 4, alive=False, alignment="VILLAGER"),
    )

    core = get_living_core_players(state)

    assert [player.player_id for player in core] == ["v1", "m1"]

    print("get_living_core_players PASS")


def test_mark_player_left_is_not_death():
    state = make_state()

    add_player(state, make_player("p1", 1))

    mark_player_left(state, "p1")

    player = state.players["p1"]

    assert player.in_game is False
    assert player.alive is False
    assert player.death_info is None

    print("mark_player_left_is_not_death PASS")


def test_mark_player_dead_preserves_in_game():
    state = make_state()

    add_player(state, make_player("p1", 1))

    mark_player_dead(
        state,
        "p1",
        death_info={
            "cause": "NIGHT_KILL",
        },
    )

    player = state.players["p1"]

    assert player.alive is False
    assert player.in_game is True
    assert player.death_info == {
        "cause": "NIGHT_KILL",
    }

    print("mark_player_dead_preserves_in_game PASS")


def test_dead_player_can_be_resurrected():
    state = make_state()

    add_player(state, make_player("p1", 1))

    mark_player_dead(
        state,
        "p1",
        death_info={
            "cause": "NIGHT_KILL",
        },
    )

    mark_player_resurrected(state, "p1")

    player = state.players["p1"]

    assert player.alive is True
    assert player.in_game is True
    assert player.death_info is None

    print("dead_player_can_be_resurrected PASS")


def test_removed_player_cannot_be_resurrected():
    state = make_state()

    add_player(state, make_player("p1", 1))

    mark_player_left(state, "p1")

    try:
        mark_player_resurrected(state, "p1")
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("removed_player_cannot_be_resurrected PASS")


def test_phase_state_update():
    state = make_state()

    new_phase = PhaseState(
        phase="DAY",
        round_number=0,
    )

    set_phase_state(state, new_phase)

    assert state.phase_state.phase == "DAY"
    assert state.phase_state.round_number == 0

    print("phase_state_update PASS")


def test_starting_core_players():
    state = make_state()

    set_starting_core_players(state, 13)

    assert state.starting_core_players == 13

    print("starting_core_players PASS")


def test_starting_core_players_invalid():
    state = make_state()

    try:
        set_starting_core_players(state, 0)
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("starting_core_players_invalid PASS")


def test_unknown_player_rejected():
    state = make_state()

    try:
        mark_player_dead(
            state,
            "missing",
            death_info={"cause": "NIGHT_KILL"},
        )
        raise AssertionError("Expected GameStateError")
    except GameStateError:
        pass

    print("unknown_player_rejected PASS")


def run_all_tests():
    test_day_vote_state_defaults_to_empty()
    test_day_vote_state_can_store_voting_context()
    test_add_player()
    test_max_players_enforced()
    test_duplicate_player_id_rejected()
    test_duplicate_seat_rejected()
    test_get_living_players()
    test_get_living_core_players()
    test_mark_player_left_is_not_death()
    test_mark_player_dead_preserves_in_game()
    test_dead_player_can_be_resurrected()
    test_removed_player_cannot_be_resurrected()
    test_phase_state_update()
    test_starting_core_players()
    test_starting_core_players_invalid()
    test_unknown_player_rejected()

    print("Game state core tests completed.")


if __name__ == "__main__":
    run_all_tests()

def test_starting_core_is_setup_baseline_not_current_core_cap():
    state = RuntimeGameState(
        game_id="g1",
        room_code="ROOM1",
        phase_state=PhaseState(phase=GamePhase.DAY, round_number=1),
        mode="normal",
        ruleset_version="1.0.0",
        role_config_version="1.0.0",
        mode_version="1.0.0",
        starting_core_players=3,
    )
    players = [
        RuntimePlayerState(
            player_id="m1", display_name="Mafia 1", seat=1,
            original_role="godfather", current_role="godfather",
            original_alignment="MAFIA", current_alignment="MAFIA",
            team="GROUP_MAFIA",
        ),
        RuntimePlayerState(
            player_id="m2", display_name="Mafia 2", seat=2,
            original_role="normal_mafia", current_role="normal_mafia",
            original_alignment="MAFIA", current_alignment="MAFIA",
            team="GROUP_MAFIA",
        ),
        RuntimePlayerState(
            player_id="v1", display_name="Villager 1", seat=3,
            original_role="normal_villager", current_role="normal_villager",
            original_alignment="VILLAGER", current_alignment="VILLAGER",
            team="VILLAGER",
        ),
        RuntimePlayerState(
            player_id="v2", display_name="Villager 2", seat=4,
            original_role="normal_villager", current_role="normal_villager",
            original_alignment="VILLAGER", current_alignment="VILLAGER",
            team="VILLAGER",
        ),
    ]
    for player in players:
        state.players[player.player_id] = player

    # A transformation/conversion may legitimately increase the current
    # Mafia/Villager core above the historical setup baseline.
    validate_runtime_game_state(state)
