
from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import (
    DeathResolutionPlayer,
    DeathResolver,
    create_night_kill_event,
)
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.action_resolution import ActionResolution, ResolutionEffect
from app.engine.enums import ActionKind, ResolutionOutcome
from app.engine.types import ActionIntent, ResolutionResult
from app.services.night_resolution_service import NightResolutionService


def test_simultaneous_jester_killers_are_resolved_as_one_death():
    players = {
        "jester": DeathResolutionPlayer(
            "jester", True, True, seat=1, current_role="jester",
            current_alignment="NEUTRAL", team="NEUTRAL",
        ),
        "mafia": DeathResolutionPlayer(
            "mafia", True, True, seat=2, current_role="godfather",
            current_alignment="MAFIA", team="GROUP_MAFIA",
        ),
        "villager": DeathResolutionPlayer(
            "villager", True, True, seat=3, current_role="sergeant",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "jester", "mafia",
            metadata={"killer_power_id": "group_mafia_kill"},
        )
    )
    queue.enqueue(
        create_night_kill_event(
            "jester", "villager",
            metadata={"killer_power_id": "sergeant_kill"},
        )
    )

    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["jester"].alive is False
    assert result.updated_players["jester"].current_role == "jester"
    assert len(result.finalized_deaths) == 1
    assert set(result.finalized_deaths[0].contributing_source_ids) == {"mafia", "villager"}


def test_converter_uses_qualifying_power_from_any_simultaneous_killer():
    players = {
        "converter": DeathResolutionPlayer(
            "converter", True, True, seat=1, current_role="converter",
            current_alignment="MAFIA", team="GROUP_MAFIA",
        ),
        "nonqual": DeathResolutionPlayer(
            "nonqual", True, True, seat=2, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "gunner": DeathResolutionPlayer(
            "gunner", True, True, seat=3, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "target": DeathResolutionPlayer(
            "target", True, True, seat=4, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "converter", "nonqual",
            metadata={"killer_power_id": "some_other_kill"},
        )
    )
    queue.enqueue(
        create_night_kill_event(
            "converter", "gunner",
            metadata={"killer_power_id": "gun_kill"},
        )
    )

    result = DeathResolver().resolve(
        queue,
        players,
        converter_choices={"converter": "target"},
    )

    assert result.updated_players["converter"].alive is False
    assert result.updated_players["target"].current_role == "normal_mafia"


def test_granny_reacts_to_multiple_solo_killers():
    players = {
        "granny": DeathResolutionPlayer(
            "granny", True, True, seat=1, current_role="granny",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "jack": DeathResolutionPlayer(
            "jack", True, True, seat=2, current_role="jack",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "sergeant": DeathResolutionPlayer(
            "sergeant", True, True, seat=3, current_role="sergeant",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "granny", "jack",
            metadata={"killer_power_id": "jack_kill"},
        )
    )
    queue.enqueue(
        create_night_kill_event(
            "granny", "sergeant",
            metadata={"killer_power_id": "sergeant_kill"},
        )
    )

    result = DeathResolver().resolve(queue, players)

    assert {d.victim_id for d in result.finalized_deaths} == {"granny", "jack", "sergeant"}


def test_granny_resolves_group_and_solo_retaliation_when_both_attack():
    players = {
        "granny": DeathResolutionPlayer(
            "granny", True, True, seat=1, current_role="granny",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "mafia": DeathResolutionPlayer(
            "mafia", True, True, seat=2, current_role="godfather",
            current_alignment="MAFIA", team="GROUP_MAFIA",
        ),
        "jack": DeathResolutionPlayer(
            "jack", True, True, seat=3, current_role="jack",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "mafia2": DeathResolutionPlayer(
            "mafia2", True, True, seat=4, current_role="godfather",
            current_alignment="MAFIA", team="GROUP_MAFIA",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "granny", "mafia",
            metadata={"killer_power_id": "group_mafia_kill"},
        )
    )
    queue.enqueue(
        create_night_kill_event(
            "granny", "jack",
            metadata={"killer_power_id": "jack_kill"},
        )
    )

    result = DeathResolver().resolve(queue, players)

    dead = {d.victim_id for d in result.finalized_deaths}
    assert "granny" in dead
    assert "jack" in dead
    # Batch 6: Group Mafia sacrifice is a vote, not an automatic selection.
    assert not ({"mafia", "mafia2"} & dead)
    pending = [effect for effect in result.effects if effect.effect_type == "GRANNY_GROUP_MAFIA_SACRIFICE_PENDING"]
    assert pending
    assert set(pending[0].data["eligible_ids"]) == {"mafia", "mafia2"}


def test_boom_chain_uses_current_living_seating():
    players = {
        "v1": DeathResolutionPlayer(
            "v1", True, True, seat=1, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "boom1": DeathResolutionPlayer(
            "boom1", True, True, seat=2, current_role="boom",
            current_alignment="NEUTRAL", team="NEUTRAL",
        ),
        "boom2": DeathResolutionPlayer(
            "boom2", True, True, seat=3, current_role="boom",
            current_alignment="NEUTRAL", team="NEUTRAL",
        ),
        "v2": DeathResolutionPlayer(
            "v2", True, True, seat=4, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "boom1", "killer",
            metadata={"killer_power_id": "jack_kill"},
        )
    )

    result = DeathResolver().resolve(queue, players)

    assert {d.victim_id for d in result.finalized_deaths} == {"boom1", "boom2", "v1", "v2"}


def test_boom_death_trigger_does_not_trigger_granny_retaliation():
    players = {
        "boom": DeathResolutionPlayer(
            "boom", True, True, seat=1, current_role="boom",
            current_alignment="NEUTRAL", team="NEUTRAL",
        ),
        "granny": DeathResolutionPlayer(
            "granny", True, True, seat=2, current_role="granny",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
        "v": DeathResolutionPlayer(
            "v", True, True, seat=3, current_role="normal_villager",
            current_alignment="VILLAGER", team="VILLAGER",
        ),
    }
    queue = DeathQueue()
    queue.enqueue(
        create_night_kill_event(
            "boom", "killer",
            metadata={"killer_power_id": "jack_kill"},
        )
    )
    result = DeathResolver().resolve(queue, players)

    assert {d.victim_id for d in result.finalized_deaths} == {"boom", "granny"}
    assert result.updated_players["granny"].alive is False
    assert result.updated_players["v"].alive is True


def test_thorne_copy_reverts_when_original_target_is_witch_resurrected():
    state = RuntimeGameState(
        game_id="g",
        room_code="R",
        phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended",
        ruleset_version="1.2.0",
        role_config_version="1.0.0",
        mode_version="1.0.0",
    )
    state.players["thorne"] = RuntimePlayerState(
        player_id="thorne", display_name="Thorne", seat=1,
        current_role="thorne", current_alignment="NEUTRAL", team="NEUTRAL",
        powers={"copy_target_role": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
    )
    state.players["doctor"] = RuntimePlayerState(
        player_id="doctor", display_name="Doctor", seat=2,
        current_role="doctor", current_alignment="VILLAGER", team="VILLAGER",
        powers={"protect": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}},
    )
    state.players["witch"] = RuntimePlayerState(
        player_id="witch", display_name="Witch", seat=3,
        current_role="witch", current_alignment="VILLAGER", team="VILLAGER",
        powers={"resurrect": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}},
    )

    from app.engine.action_resolution import ActionResolver, ResolutionContext
    from app.engine.action_validation import ValidationContext, ValidationPlayer

    validation = ValidationContext(
        phase=GamePhase.NIGHT,
        round_number=1,
        round_zero_powers_enabled=True,
        players={
            "thorne": ValidationPlayer("thorne", True, True, "CONNECTED", "thorne", state.players["thorne"].powers),
            "doctor": ValidationPlayer("doctor", True, True, "CONNECTED", "doctor", state.players["doctor"].powers),
            "witch": ValidationPlayer("witch", True, True, "CONNECTED", "witch", state.players["witch"].powers),
        },
    )
    context = ResolutionContext(
        validation_context=validation,
        player_states={
            pid: {
                "player_id": pid,
                "current_role": p.current_role,
                "current_alignment": p.current_alignment,
                "team": p.team,
                "alive": p.alive,
                "in_game": p.in_game,
                "powers": p.powers,
                "statuses": p.statuses,
                "role_history": p.role_history,
            }
            for pid, p in state.players.items()
        },
    )
    thorne = ActionResolver().resolve(
        ActionIntent("thorne", ActionKind.NIGHT_POWER, "copy_target_role", ("doctor",)),
        context,
    )
    witch = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="witch",
            action_kind=ActionKind.NIGHT_POWER,
            power_id="resurrect",
            target_ids=("doctor",),
            successful_targets=("doctor",),
            blocked_targets=(),
            message="Resurrect doctor",
        ),
        effects=(
            ResolutionEffect(
                effect_type="RESURRECT",
                actor_id="witch",
                target_ids=("doctor",),
                data={},
            ),
        ),
    )

    result = NightResolutionService(state).resolve((thorne, witch))

    assert state.players["doctor"].alive is True
    assert state.players["thorne"].current_role == "normal_villager"
    assert state.players["thorne"].current_alignment == "VILLAGER"
    assert state.players["thorne"].team == "VILLAGER"
