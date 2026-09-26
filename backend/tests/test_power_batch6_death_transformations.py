
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.death_queue import DeathQueue, FinalizedDeath
from app.engine.death_resolution import DeathResolutionPlayer, DeathResolver, create_night_kill_event
from app.engine.death_triggers import DeathTriggerContext, build_default_registry
from app.engine.enums import ActionKind, DeathCause, Phase
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import PhaseState, GamePhase
from app.engine.types import ActionIntent


def _death_players(**overrides):
    base = {
        "jester": DeathResolutionPlayer(
            "jester", True, True, seat=1, current_role="jester",
            current_alignment="NEUTRAL", team="NEUTRAL"
        ),
        "mafia": DeathResolutionPlayer(
            "mafia", True, True, seat=2, current_role="godfather",
            current_alignment="MAFIA", team="GROUP_MAFIA"
        ),
        "villager": DeathResolutionPlayer(
            "villager", True, True, seat=3, current_role="doctor",
            current_alignment="VILLAGER", team="VILLAGER"
        ),
    }
    base.update(overrides)
    return base


def test_jester_survives_group_mafia_kill_and_becomes_normal_villager():
    players = _death_players()
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("jester", "mafia", metadata={"killer_power_id": "group_mafia_kill"}))

    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["jester"].alive is True
    assert result.updated_players["jester"].current_role == "normal_villager"
    assert result.updated_players["jester"].current_alignment == "VILLAGER"
    assert not any(d.victim_id == "jester" for d in result.finalized_deaths)


def test_jester_survives_villager_solo_kill_and_becomes_normal_mafia():
    players = _death_players()
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("jester", "villager", metadata={"killer_power_id": "sergeant_kill"}))

    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["jester"].alive is True
    assert result.updated_players["jester"].current_role == "normal_mafia"
    assert result.updated_players["jester"].team == "GROUP_MAFIA"
    assert not any(d.victim_id == "jester" for d in result.finalized_deaths)


def test_jester_dies_when_group_mafia_and_villager_solo_killer_both_hit():
    players = _death_players()
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("jester", "mafia", metadata={"killer_power_id": "group_mafia_kill"}))
    queue.enqueue(create_night_kill_event("jester", "villager", metadata={"killer_power_id": "sergeant_kill"}))

    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["jester"].alive is False
    assert any(d.victim_id == "jester" for d in result.finalized_deaths)


def test_jester_day_voteout_becomes_normal_mafia_and_survives():
    from app.engine.death_resolution import create_day_vote_death_event
    players = _death_players()
    queue = DeathQueue()
    queue.enqueue(create_day_vote_death_event("jester"))

    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["jester"].alive is True
    assert result.updated_players["jester"].current_role == "normal_mafia"
    assert not any(d.victim_id == "jester" for d in result.finalized_deaths)


def test_rogue_first_group_attack_survives_and_transfers_corruptor_link():
    rogue = DeathResolutionPlayer(
        "rogue", True, True, seat=1, current_role="rogue",
        current_alignment="VILLAGER", team="VILLAGER"
    )
    corruptor = DeathResolutionPlayer(
        "corruptor", True, True, seat=2, current_role="corruptor",
        current_alignment="MAFIA", team="GROUP_MAFIA",
        statuses={"corrupt_target_id": "other"}
    )
    other = DeathResolutionPlayer(
        "other", True, True, seat=3, current_role="doctor",
        current_alignment="VILLAGER", team="VILLAGER",
        statuses={"corrupted": True, "corrupted_by": "corruptor"}
    )
    mafia = DeathResolutionPlayer(
        "mafia", True, True, seat=4, current_role="godfather",
        current_alignment="MAFIA", team="GROUP_MAFIA"
    )
    players = {"rogue": rogue, "corruptor": corruptor, "other": other, "mafia": mafia}

    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("rogue", "mafia", metadata={"killer_power_id": "group_mafia_kill"}))
    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["rogue"].alive is True
    assert result.updated_players["rogue"].statuses["corrupted_by"] == "corruptor"
    assert result.updated_players["corruptor"].statuses["corrupt_target_id"] == "rogue"
    assert not any(d.victim_id == "rogue" for d in result.finalized_deaths)


def test_rogue_solo_attack_kills_rogue_and_linked_corruptor():
    rogue = DeathResolutionPlayer(
        "rogue", True, True, seat=1, current_role="rogue",
        current_alignment="VILLAGER", team="VILLAGER",
        statuses={"corrupted": True, "corrupted_by": "corruptor"}
    )
    corruptor = DeathResolutionPlayer(
        "corruptor", True, True, seat=2, current_role="corruptor",
        current_alignment="MAFIA", team="GROUP_MAFIA",
        statuses={"corrupt_target_id": "rogue"}
    )
    villager = DeathResolutionPlayer(
        "villager", True, True, seat=3, current_role="doctor",
        current_alignment="VILLAGER", team="VILLAGER"
    )
    players = {"rogue": rogue, "corruptor": corruptor, "villager": villager}

    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("rogue", "villager", metadata={"killer_power_id": "sergeant_kill"}))
    result = DeathResolver().resolve(queue, players)

    assert result.updated_players["rogue"].alive is False
    assert result.updated_players["corruptor"].alive is False
    assert {d.victim_id for d in result.finalized_deaths} == {"rogue", "corruptor"}


def test_thorne_kill_copies_target_role_only_after_successful_death():
    players = {
        "thorne": RuntimePlayerState(
            "thorne", "Thorne", 1, current_role="thorne",
            current_alignment="NEUTRAL", team="NEUTRAL",
            powers={"copy_target_role": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}
        ),
        "doctor": RuntimePlayerState(
            "doctor", "Doctor", 2, current_role="doctor",
            current_alignment="VILLAGER", team="VILLAGER",
            powers={"protect": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}}
        ),
    }
    state = RuntimeGameState(
        game_id="g", room_code="R", phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended", ruleset_version="1", role_config_version="1", mode_version="1",
        players=players,
    )
    context = ResolutionContext(
        validation_context=ValidationContext(
            phase=Phase.NIGHT, round_number=1, round_zero_powers_enabled=True,
            players={
                "thorne": ValidationPlayer("thorne", True, True, "CONNECTED", "thorne", players["thorne"].powers),
                "doctor": ValidationPlayer("doctor", True, True, "CONNECTED", "doctor", players["doctor"].powers),
            }
        ),
        player_states={
            "thorne": {"current_role":"thorne","current_alignment":"NEUTRAL","team":"NEUTRAL","alive":True,"in_game":True,"powers":players["thorne"].powers,"role_history":[],"statuses":{}},
            "doctor": {"current_role":"doctor","current_alignment":"VILLAGER","team":"VILLAGER","alive":True,"in_game":True,"powers":players["doctor"].powers,"role_history":[],"statuses":{}},
        },
    )
    resolution = ActionResolver().resolve(
        ActionIntent("thorne", ActionKind.NIGHT_POWER, "copy_target_role", ("doctor",)),
        context,
    )
    assert resolution.result.outcome.value == "SUCCESS"
    assert any(e.effect_type == "THORNE_COPY_ON_SUCCESS" for e in resolution.effects)
    assert any(e.effect_type == "NIGHT_KILL_ATTEMPT" for e in resolution.effects)
