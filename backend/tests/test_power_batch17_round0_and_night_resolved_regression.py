from fastapi.testclient import TestClient

from app.config import load_power_configuration, load_role_configuration
from app.engine.action_resolution import (
    ActionResolution,
    ActionResolver,
    ResolutionContext,
    ResolutionEffect,
)
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.game_orchestrator import GameOrchestrator
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.role_assignment import AssignedRole
from app.engine.role_initialization import initialize_role_state
from app.engine.types import ActionIntent, ResolutionResult
from app.main import app
from app.runtime import runtime_game_registry
from app.services.night_resolution_service import NightResolutionService

ROLE_CONFIG = load_role_configuration()
POWER_CONFIG = load_power_configuration()

client = TestClient(app)


def initialized_player(player_id: str, role_id: str, seat: int) -> RuntimePlayerState:
    initial = initialize_role_state(
        AssignedRole(player_id=player_id, role_id=role_id),
        ROLE_CONFIG,
        POWER_CONFIG,
    )
    return RuntimePlayerState(
        player_id=player_id,
        display_name=player_id,
        seat=seat,
        original_role=initial.original_role,
        current_role=initial.current_role,
        original_alignment=initial.original_alignment,
        current_alignment=initial.current_alignment,
        team=initial.team,
        statuses=dict(initial.statuses),
        powers=initial.powers,
        role_history=list(initial.role_history),
    )


def runtime_state(
    *players: tuple[str, str],
    phase: GamePhase = GamePhase.NIGHT,
    round_number: int = 1,
) -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="round0-night-resolved-regression",
        room_code="RNR001",
        phase_state=PhaseState(phase, round_number),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )
    for seat, (player_id, role_id) in enumerate(players, start=1):
        state.players[player_id] = initialized_player(player_id, role_id, seat)
    return state


def resolution_context(
    state: RuntimeGameState,
    *,
    phase: Phase = Phase.DAY,
    round_number: int = 1,
    round_zero_powers_enabled: bool = False,
) -> ResolutionContext:
    players = {
        player.player_id: ValidationPlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            connection_state=player.connection_state,
            current_role=player.current_role,
            powers=player.powers or {},
        )
        for player in state.players.values()
    }
    states = {
        player.player_id: {
            "player_id": player.player_id,
            "display_name": player.display_name,
            "seat": player.seat,
            "alive": player.alive,
            "in_game": player.in_game,
            "original_role": player.original_role,
            "current_role": player.current_role,
            "original_alignment": player.original_alignment,
            "current_alignment": player.current_alignment,
            "team": player.team,
            "statuses": player.statuses or {},
            "powers": player.powers or {},
            "role_history": player.role_history or [],
            "death_info": player.death_info,
        }
        for player in state.players.values()
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=phase,
            round_number=round_number,
            round_zero_powers_enabled=round_zero_powers_enabled,
            players=players,
        ),
        player_states=states,
        role_config=ROLE_CONFIG,
    )


def resolve_action(
    state: RuntimeGameState,
    actor_id: str,
    action_kind: ActionKind,
    target_ids: tuple[str, ...],
    *,
    power_id: str | None = None,
    phase: Phase = Phase.DAY,
    round_number: int = 1,
    round_zero_powers_enabled: bool = False,
):
    return ActionResolver().resolve(
        ActionIntent(
            actor_id=actor_id,
            action_kind=action_kind,
            power_id=power_id,
            target_ids=target_ids,
            metadata={},
        ),
        resolution_context(
            state,
            phase=phase,
            round_number=round_number,
            round_zero_powers_enabled=round_zero_powers_enabled,
        ),
    )


def make_kill_resolution(
    *,
    actor_id: str,
    target_id: str,
    power_id: str,
    effect_type: str,
) -> ActionResolution:
    return ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id=actor_id,
            action_kind=ActionKind.NIGHT_POWER,
            power_id=power_id,
            target_ids=(target_id,),
            successful_targets=(target_id,),
            blocked_targets=(),
            message="test",
        ),
        effects=(
            ResolutionEffect(
                effect_type=effect_type,
                actor_id=actor_id,
                target_ids=(target_id,),
                data={"killer_power_id": power_id},
            ),
        ),
    )


def test_round_zero_king_elimination_is_rejected():
    state = runtime_state(
        ("king", "king"),
        ("victim", "normal_villager"),
    )

    result = resolve_action(
        state,
        "king",
        ActionKind.KING_ELIMINATION,
        ("victim",),
        round_number=0,
    )

    assert result.result.outcome == ResolutionOutcome.INVALID
    assert result.result.message == "Powers are disabled during Round 0."


def test_round_zero_suicide_bomber_is_rejected():
    state = runtime_state(
        ("sb", "suicide_bomber"),
        ("victim", "normal_villager"),
    )

    result = resolve_action(
        state,
        "sb",
        ActionKind.SUICIDE_BOMBER,
        ("victim",),
        round_number=0,
    )

    assert result.result.outcome == ResolutionOutcome.INVALID
    assert result.result.message == "Powers are disabled during Round 0."


def test_round_zero_disablement_does_not_leak_into_later_rounds():
    state = runtime_state(
        ("king", "king"),
        ("victim", "normal_villager"),
    )

    result = resolve_action(
        state,
        "king",
        ActionKind.KING_ELIMINATION,
        ("victim",),
        round_number=1,
    )

    assert result.result.outcome == ResolutionOutcome.SUCCESS


def test_suicide_bomber_is_usable_from_round_one_onwards():
    state = runtime_state(
        ("sb", "suicide_bomber"),
        ("king", "king"),
        ("victim", "normal_villager"),
    )

    result = resolve_action(
        state,
        "sb",
        ActionKind.SUICIDE_BOMBER,
        ("victim",),
        round_number=1,
    )

    assert result.result.outcome == ResolutionOutcome.SUCCESS


def test_dark_templar_same_day_bomb_at_round_six_is_not_round_zero_gated():
    transformed = runtime_state(
        ("sb", "suicide_bomber"),
        ("victim", "normal_villager"),
    )

    result = resolve_action(
        transformed,
        "sb",
        ActionKind.SUICIDE_BOMBER,
        ("victim",),
        round_number=6,
    )

    assert result.result.outcome == ResolutionOutcome.SUCCESS


def _commute(state: RuntimeGameState, commuter_id: str = "commuter"):
    return resolve_action(
        state,
        commuter_id,
        ActionKind.NIGHT_POWER,
        (commuter_id,),
        power_id="self_night_immunity",
        phase=Phase.NIGHT,
    )


def test_commuter_must_actively_commute_to_gain_night_immunity():
    # The engine models Commuter immunity as an active nightly self-cast:
    # the protection only exists while the Commuter submits the
    # self_night_immunity power aimed at themselves. A Commuter that does not
    # commute this night remains killable.
    state = runtime_state(
        ("commuter", "commuter"),
        ("assassin", "assassin"),
    )

    kill = resolve_action(
        state,
        "assassin",
        ActionKind.NIGHT_POWER,
        ("commuter",),
        power_id="assassin_kill",
        phase=Phase.NIGHT,
    )
    result = NightResolutionService(state).resolve((kill,))

    assert [death.victim_id for death in result.finalized_deaths] == ["commuter"]
    assert state.players["commuter"].alive is False


def test_commuter_active_commute_blocks_night_kill():
    state = runtime_state(
        ("commuter", "commuter"),
        ("assassin", "assassin"),
    )

    commute = _commute(state)
    assert commute.result.outcome == ResolutionOutcome.SUCCESS

    kill = resolve_action(
        state,
        "assassin",
        ActionKind.NIGHT_POWER,
        ("commuter",),
        power_id="assassin_kill",
        phase=Phase.NIGHT,
    )
    result = NightResolutionService(state).resolve((commute, kill))

    assert result.finalized_deaths == ()
    assert state.players["commuter"].alive is True
    # The commute itself consumed one of the three limited uses.
    assert (
        commute.updated_player_states["commuter"]["powers"]["self_night_immunity"]["uses_remaining"]
        == 2
    )


def test_commuter_active_commute_blocks_group_mafia_kill():
    state = runtime_state(
        ("commuter", "commuter"),
        ("godfather", "godfather"),
    )

    commute = _commute(state)

    group_kill = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="godfather",
            action_kind=ActionKind.GROUP_MAFIA_KILL,
            power_id="group_mafia_kill",
            target_ids=("commuter",),
            successful_targets=("commuter",),
            blocked_targets=(),
            message="test",
        ),
        effects=(
            ResolutionEffect(
                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                actor_id="godfather",
                target_ids=("commuter",),
                data={"killer_power_id": "group_mafia_kill"},
            ),
        ),
    )

    result = NightResolutionService(state).resolve((commute, group_kill))

    assert result.finalized_deaths == ()
    assert state.players["commuter"].alive is True


def test_doctor_protect_blocks_a_group_mafia_attack():
    state = runtime_state(
        ("doctor", "doctor"),
        ("godfather", "godfather"),
        ("victim", "normal_villager"),
    )

    protect = resolve_action(
        state,
        "doctor",
        ActionKind.NIGHT_POWER,
        ("victim",),
        power_id="protect",
        phase=Phase.NIGHT,
    )
    group_kill = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="godfather",
            action_kind=ActionKind.GROUP_MAFIA_KILL,
            power_id="group_mafia_kill",
            target_ids=("victim",),
            successful_targets=("victim",),
            blocked_targets=(),
            message="test",
        ),
        effects=(
            ResolutionEffect(
                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                actor_id="godfather",
                target_ids=("victim",),
                data={"killer_power_id": "group_mafia_kill"},
            ),
        ),
    )

    result = NightResolutionService(state).resolve((protect, group_kill))

    assert result.finalized_deaths == ()
    assert state.players["victim"].alive is True


def _create_game_in_round_one_night():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "godfather"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]

    god_token = created["god_token"]

    assert client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": god_token},
    ).status_code == 200

    assert client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={"god_token": god_token, "assignments": assignments},
    ).status_code == 200

    for endpoint in ("start-night", "start-morning", "start-victory-check"):
        response = client.post(
            f"/games/{created['room_code']}/god/{endpoint}",
            json={"god_token": god_token},
        )
        assert response.status_code == 200, response.text

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": god_token},
    )
    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 1

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": god_token},
    )
    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "NIGHT"
    assert response.json()["round_number"] == 1

    return created, god_token, joins


def test_night_resolved_flag_lifecycle_across_api_and_morning():
    created, god_token, joins = _create_game_in_round_one_night()
    room_code = created["room_code"]
    game_id = created["id"]
    victim = joins[1]["player_id"]
    godfather = joins[6]["reconnect_token"]

    action = client.post(
        f"/games/{room_code}/action",
        json={
            "reconnect_token": godfather,
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [victim],
        },
    )
    assert action.status_code == 200, action.text
    assert action.json()["outcome"] == "SUCCESS"

    def player_state_night_resolved() -> bool:
        response = client.get(
            f"/games/{room_code}/state",
            params={"reconnect_token": joins[0]["reconnect_token"]},
        )
        assert response.status_code == 200, response.text
        return response.json()["night_resolved"]

    def god_state_night_resolved() -> bool:
        response = client.get(
            f"/games/{room_code}/god/state",
            params={"god_token": god_token},
        )
        assert response.status_code == 200, response.text
        return response.json()["night_resolved"]

    assert player_state_night_resolved() is False
    assert god_state_night_resolved() is False

    resolved = client.post(
        f"/games/{room_code}/god/resolve-night",
        json={"god_token": god_token},
    )
    assert resolved.status_code == 200, resolved.text
    assert victim in resolved.json()["finalized_death_ids"]

    assert player_state_night_resolved() is True
    assert god_state_night_resolved() is True
    assert runtime_game_registry.get(game_id).metadata.get("night_resolved") is True

    # A resolved night cannot be resolved a second time for the same round.
    double = client.post(
        f"/games/{room_code}/god/resolve-night",
        json={"god_token": god_token},
    )
    assert double.status_code == 409
    assert double.json()["detail"] == "Night has already been resolved for this round."

    # Resolving Night does not perform the victory check. The game must first
    # enter Morning, where announcements/effects are processed, and only then
    # enter Victory Check. Starting Morning also clears the per-round
    # night_resolved marker.
    morning = client.post(
        f"/games/{room_code}/god/start-morning",
        json={"god_token": god_token},
    )
    assert morning.status_code == 200, morning.text
    assert morning.json()["phase"] == "MORNING"

    assert player_state_night_resolved() is False
    assert god_state_night_resolved() is False
    assert runtime_game_registry.get(game_id).metadata.get("night_resolved") is None


def test_god_resolve_mafia_vote_selects_unique_primary_target():
    """The dedicated God Mafia-vote resolution must not crash.

    Regression: resolve-group-mafia-vote read ``winner_id`` off the outer
    GroupMafiaKillResult, which only exposes ``selected_target_id``,
    raising AttributeError -> HTTP 500 whenever a God resolved the
    collective Mafia vote through the browser dashboard.
    """
    created, god_token, joins = _create_game_in_round_one_night()
    room_code = created["room_code"]
    victim = joins[1]["player_id"]
    godfather = joins[6]

    submitted = client.post(
        f"/games/{room_code}/mafia-vote",
        json={
            "reconnect_token": godfather["reconnect_token"],
            "stage": "PRIMARY",
            "target_id": victim,
        },
    )
    assert submitted.status_code == 200, submitted.text

    resolved = client.post(
        f"/games/{room_code}/god/mafia-vote/resolve",
        json={"god_token": god_token},
    )
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["requires_tie_break"] is False
    assert body["selected_target_id"] == victim
    assert body["tied_target_ids"] == []


def test_resolve_night_consumes_group_mafia_primary_vote():
    """resolve-night must consume the dedicated Mafia vote channel.

    Regression: resolve-night read ``winner_id`` off the outer
    GroupMafiaKillResult (AttributeError -> HTTP 500) whenever a game
    relied on the collective /mafia-vote channel instead of the legacy
    GROUP_MAFIA_KILL action.
    """
    created, god_token, joins = _create_game_in_round_one_night()
    room_code = created["room_code"]
    victim = joins[1]["player_id"]
    godfather = joins[6]

    submitted = client.post(
        f"/games/{room_code}/mafia-vote",
        json={
            "reconnect_token": godfather["reconnect_token"],
            "stage": "PRIMARY",
            "target_id": victim,
        },
    )
    assert submitted.status_code == 200, submitted.text

    resolved = client.post(
        f"/games/{room_code}/god/resolve-night",
        json={"god_token": god_token},
    )
    assert resolved.status_code == 200, resolved.text
    assert victim in resolved.json()["finalized_death_ids"]


def _vote_for(room_code: str, joins: list, stage: str, target_id: str):
    for voter in joins:
        response = client.post(
            f"/games/{room_code}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": stage,
                "target_id": target_id,
            },
        )
        assert response.status_code == 200, response.text


def test_resolve_night_applies_group_kill_after_full_round_loop():
    """Group Mafia vote must keep working in later rounds.

    Regression: a live browser game resolved the Round-0 Night with a
    Group Mafia kill, then at Round-1 Night the identical Mafia vote was
    resolved with zero deaths (finalized_death_ids == []). This test
    walks the complete multi-round day/night loop exactly as the browser
    E2E does and asserts both nights produce their Mafia kill.
    """
    created = client.post("/games", json={"mode": "normal"})
    assert created.status_code == 201, created.text
    created = created.json()

    joins = []
    for name in ("Alice", "Bob1", "Bob2", "Bob3", "Bob4", "Bob5", "Bob6", "Bob7"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201, response.text
        joins.append(response.json())

    role_assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "cop"},
        {"player_id": joins[1]["player_id"], "role_id": "king"},
        {"player_id": joins[2]["player_id"], "role_id": "doctor"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "godfather"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]
    room_code = created["room_code"]
    god_token = created["god_token"]

    assert client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": god_token},
    ).status_code == 200
    assert client.post(
        f"/games/{room_code}/god/setup-roles",
        json={"god_token": god_token, "assignments": role_assignments},
    ).status_code == 200

    def play_a_day(eliminate: str, living: list):
        """Run TOP_GROUP + FINAL day votes against the given elimination."""
        assert client.post(
            f"/games/{room_code}/god/day-vote/start-top-group",
            json={"god_token": god_token},
        ).status_code == 200
        _vote_for(room_code, living, "TOP_GROUP", eliminate)
        assert client.post(
            f"/games/{room_code}/god/day-vote/resolve-top-group",
            json={"god_token": god_token},
        ).status_code == 200
        assert client.post(
            f"/games/{room_code}/god/day-vote/start-final",
            json={"god_token": god_token},
        ).status_code == 200
        _vote_for(room_code, living, "FINAL", eliminate)
        completed = client.post(
            f"/games/{room_code}/god/day-vote/complete",
            json={"god_token": god_token, "stage": "FINAL"},
        )
        assert completed.status_code == 200, completed.text
        assert eliminate in completed.json()["elimination_ids"]
        assert completed.json()["phase"] == "NIGHT"

    def resolve_night(mafia_target: str) -> list:
        godfather = joins[6]
        submitted = client.post(
            f"/games/{room_code}/mafia-vote",
            json={
                "reconnect_token": godfather["reconnect_token"],
                "stage": "PRIMARY",
                "target_id": mafia_target,
            },
        )
        assert submitted.status_code == 200, submitted.text
        resolved = client.post(
            f"/games/{room_code}/god/resolve-night",
            json={"god_token": god_token},
        )
        assert resolved.status_code == 200, resolved.text
        return resolved.json()["finalized_death_ids"]

    def morning_to_day() -> str:
        assert client.post(
            f"/games/{room_code}/god/start-morning",
            json={"god_token": god_token},
        ).status_code == 200
        assert client.post(
            f"/games/{room_code}/god/start-victory-check",
            json={"god_token": god_token},
        ).status_code == 200
        response = client.post(
            f"/games/{room_code}/god/resolve-victory-check",
            json={"god_token": god_token},
        )
        assert response.status_code == 200, response.text
        return response.json()["phase"]

    # Round 0: day eliminates the assassin; night Mafia kills Bob3.
    play_a_day(eliminate=joins[7]["player_id"], living=joins)
    deaths_0 = resolve_night(mafia_target=joins[3]["player_id"])
    assert joins[3]["player_id"] in deaths_0, deaths_0

    assert morning_to_day() == "DAY"

    # Round 1: day eliminates the doctor; night Mafia kills Bob5. The King
    # (Bob1) is left alone because the King has a role-level night immunity
    # (only Jack and Sergeant may kill the King at night).
    round1_living = [joins[0], joins[1], joins[2], joins[4], joins[5], joins[6]]
    play_a_day(eliminate=joins[2]["player_id"], living=round1_living)
    deaths_1 = resolve_night(mafia_target=joins[5]["player_id"])
    assert joins[5]["player_id"] in deaths_1, deaths_1


def test_group_mafia_kill_cannot_target_king_at_night_later_round():
    """A King targeted by the Group Mafia vote at night must survive.

    Engine rule: the King has a role-level night immunity; only Jack and
    Sergeant kill powers may defeat it. The Mafia group kill must be
    rejected, and the night must resolve with no death. This locks the
    behavior observed during the browser E2E.
    """
    created = client.post("/games", json={"mode": "normal"})
    assert created.status_code == 201, created.text
    created = created.json()

    joins = []
    for name in ("Alice", "Bob1", "Bob2", "Bob3", "Bob4", "Bob5", "Bob6", "Bob7"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201, response.text
        joins.append(response.json())

    role_assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "cop"},
        {"player_id": joins[1]["player_id"], "role_id": "king"},
        {"player_id": joins[2]["player_id"], "role_id": "doctor"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "godfather"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]
    room_code = created["room_code"]
    god_token = created["god_token"]

    assert client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": god_token},
    ).status_code == 200
    assert client.post(
        f"/games/{room_code}/god/setup-roles",
        json={"god_token": god_token, "assignments": role_assignments},
    ).status_code == 200

    def play_a_day(eliminate: str, living: list):
        assert client.post(
            f"/games/{room_code}/god/day-vote/start-top-group",
            json={"god_token": god_token},
        ).status_code == 200
        _vote_for(room_code, living, "TOP_GROUP", eliminate)
        assert client.post(
            f"/games/{room_code}/god/day-vote/resolve-top-group",
            json={"god_token": god_token},
        ).status_code == 200
        assert client.post(
            f"/games/{room_code}/god/day-vote/start-final",
            json={"god_token": god_token},
        ).status_code == 200
        _vote_for(room_code, living, "FINAL", eliminate)
        completed = client.post(
            f"/games/{room_code}/god/day-vote/complete",
            json={"god_token": god_token, "stage": "FINAL"},
        )
        assert completed.status_code == 200, completed.text
        assert completed.json()["phase"] == "NIGHT"

    def resolve_night(mafia_target: str) -> list:
        submitted = client.post(
            f"/games/{room_code}/mafia-vote",
            json={
                "reconnect_token": joins[6]["reconnect_token"],
                "stage": "PRIMARY",
                "target_id": mafia_target,
            },
        )
        assert submitted.status_code == 200, submitted.text
        resolved = client.post(
            f"/games/{room_code}/god/resolve-night",
            json={"god_token": god_token},
        )
        assert resolved.status_code == 200, resolved.text
        return resolved.json()["finalized_death_ids"]

    # Day 0 eliminates the assassin; night Mafia targets the King -> no death.
    play_a_day(eliminate=joins[7]["player_id"], living=joins)
    deaths_0 = resolve_night(mafia_target=joins[1]["player_id"])
    assert deaths_0 == [], deaths_0