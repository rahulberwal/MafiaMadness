from copy import deepcopy

from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.day_vote_resolution import DayVoteCandidateState, DayVotePlayer, get_legal_normal_candidates
from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import DeathResolutionPlayer, DeathResolver, create_day_vote_death_event, create_night_kill_event
from app.engine.enums import ActionKind, DeathCause, Phase, ResolutionOutcome
from app.engine.game_orchestrator import GameOrchestrator
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent

ROLE_CONFIG = load_role_configuration()


def _power(power_id, usage="REPEATABLE", uses=None):
    return {
        power_id: {
            "enabled": True,
            "kind": "ACTIVE",
            "usage": usage,
            "uses_remaining": uses if uses is not None else (None if usage == "REPEATABLE" else 1),
        }
    }


def _context(actor_role, actor_power, target_role="normal_villager", target_powers=None, target_alive=True, target_alignment="VILLAGER", target_team="VILLAGER", actor_statuses=None):
    actor_powers = deepcopy(actor_power)
    target_powers = deepcopy(target_powers or {})
    players = {
        "actor": ValidationPlayer("actor", True, True, "CONNECTED", actor_role, actor_powers),
        "owner": ValidationPlayer("owner", target_alive, True, "CONNECTED", target_role, target_powers),
        "victim": ValidationPlayer("victim", True, True, "CONNECTED", "normal_villager", {}),
    }
    states = {
        "actor": {
            "player_id": "actor", "current_role": actor_role, "original_role": actor_role,
            "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": actor_powers,
            "statuses": actor_statuses or {}, "alive": True, "in_game": True,
        },
        "owner": {
            "player_id": "owner", "current_role": target_role, "original_role": target_role,
            "current_alignment": target_alignment, "team": target_team, "powers": target_powers,
            "statuses": {}, "alive": target_alive, "in_game": True,
        },
        "victim": {
            "player_id": "victim", "current_role": "normal_villager", "original_role": "normal_villager",
            "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": {},
            "statuses": {}, "alive": True, "in_game": True,
        },
    }
    return ResolutionContext(
        validation_context=ValidationContext(Phase.NIGHT, 1, True, players),
        player_states=states,
        role_config=ROLE_CONFIG,
    )


def test_thief_steals_active_consumable_power_and_uses_it():
    jack_power = _power("jack_kill", "ONCE", 1)
    context = _context(
        "thief",
        _power("steal_power"),
        target_role="jack",
        target_powers=jack_power,
    )
    intent = ActionIntent(
        "actor", ActionKind.NIGHT_POWER, "steal_power", ("owner",),
        {"stolen_power_id": "jack_kill", "stolen_target_ids": ["victim"]},
    )
    result = ActionResolver().resolve(intent, context)

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "POWER_STOLEN"
    assert any(effect.effect_type == "NIGHT_KILL_ATTEMPT" for effect in result.effects)
    assert result.updated_player_states["owner"]["powers"]["jack_kill"]["uses_remaining"] == 0
    assert result.updated_player_states["actor"]["powers"]["steal_power"]["enabled"] is True


def test_thief_cannot_steal_passive_power():
    context = _context(
        "thief",
        _power("steal_power"),
        target_role="undertaker",
        target_powers={"delayed_resurrection": {"enabled": True, "kind": "PASSIVE", "usage": "PASSIVE", "uses_remaining": None}},
    )
    result = ActionResolver().resolve(
        ActionIntent("actor", ActionKind.NIGHT_POWER, "steal_power", ("owner",), {"stolen_power_id": "delayed_resurrection", "stolen_target_ids": []}),
        context,
    )
    assert result.result.outcome == ResolutionOutcome.INVALID


def test_parasite_controls_active_power_silently_and_marks_link():
    context = _context(
        "parasite",
        _power("control_power"),
        target_role="doctor",
        target_powers=_power("protect"),
    )
    intent = ActionIntent(
        "actor", ActionKind.NIGHT_POWER, "control_power", ("owner",),
        {"controlled_power_id": "protect", "controlled_target_ids": ["victim"]},
    )
    result = ActionResolver().resolve(intent, context)

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "POWER_CONTROLLED"
    assert result.effects[0].data["target_notified"] is False
    assert result.updated_player_states["actor"]["statuses"]["parasite_target_id"] == "owner"


def test_thief_privately_notifies_stolen_power_owner():
    context = _context(
        "thief",
        _power("steal_power"),
        target_role="jack",
        target_powers=_power("jack_kill", "ONCE", 1),
    )
    intent = ActionIntent(
        "actor", ActionKind.NIGHT_POWER, "steal_power", ("owner",),
        {"stolen_power_id": "jack_kill", "stolen_target_ids": ["victim"]},
    )
    result = ActionResolver().resolve(intent, context)

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    notifications = result.updated_player_states["owner"]["statuses"]["private_notifications"]
    assert notifications[-1]["type"] == "POWER_STOLEN"
    assert "stolen" in notifications[-1]["message"].lower()


def test_parasite_control_leaves_power_owner_silent():
    context = _context(
        "parasite",
        _power("control_power"),
        target_role="doctor",
        target_powers=_power("protect"),
    )
    intent = ActionIntent(
        "actor", ActionKind.NIGHT_POWER, "control_power", ("owner",),
        {"controlled_power_id": "protect", "controlled_target_ids": ["victim"]},
    )
    result = ActionResolver().resolve(intent, context)

    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.updated_player_states["owner"]["statuses"].get("private_notifications") in (None, [])


def test_parasite_dies_when_controlled_target_dies():
    players = {
        "parasite": {"current_role": "parasite", "alive": True, "in_game": True, "team": "VILLAGER", "statuses": {"parasite_target_id": "owner"}, "powers": {}},
        "owner": {"current_role": "doctor", "alive": True, "in_game": True, "team": "VILLAGER", "statuses": {}, "powers": {}},
    }
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("owner", "killer", metadata={"round_number": 1}))
    result = DeathResolver().resolve(
        queue=queue,
        players={
            pid: DeathResolutionPlayer(player_id=pid, **state)
            for pid, state in players.items()
        },
    )
    assert any(death.victim_id == "parasite" for death in result.finalized_deaths)


def test_pollster_sets_two_next_day_candidates():
    context = _context("pollster", _power("restrict_day_candidates"))
    intent = ActionIntent("actor", ActionKind.NIGHT_POWER, "restrict_day_candidates", ("owner", "victim"))
    result = ActionResolver().resolve(intent, context)
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "POLLSTER_RESTRICTION_SET"
    assert result.effects[0].target_ids == ("owner", "victim")


def test_lawyer_protection_is_once_per_round():
    context = _context("lawyer", _power("protect_from_voteout"), actor_statuses={})
    resolver = ActionResolver()
    first = resolver.resolve(
        ActionIntent("actor", ActionKind.NIGHT_POWER, "protect_from_voteout", ("owner",)),
        context,
    )
    assert first.result.outcome == ResolutionOutcome.SUCCESS

    second_context = _context(
        "lawyer", _power("protect_from_voteout"), actor_statuses={"lawyer_used_round": 1}
    )
    second = resolver.resolve(
        ActionIntent("actor", ActionKind.NIGHT_POWER, "protect_from_voteout", ("owner",)),
        second_context,
    )
    assert second.result.outcome == ResolutionOutcome.NO_EFFECT


def test_lawyer_protected_player_is_removed_from_normal_candidates():
    players = {
        "a": DayVotePlayer("a", True, True, "lawyer"),
        "b": DayVotePlayer("b", True, True, "normal_villager"),
        "c": DayVotePlayer("c", True, True, "normal_villager"),
    }
    candidates = get_legal_normal_candidates(
        players,
        DayVoteCandidateState(lawyer_protected_id="b"),
    )
    assert candidates == ("a", "c")


def test_converter_accepts_arms_dealer_gun_kill():
    from app.engine.death_triggers import DeathTriggerContext, build_default_registry
    players = {
        "converter": DeathResolutionPlayer("converter", False, True, current_role="converter", current_alignment="MAFIA", team="GROUP_MAFIA"),
        "gunner": DeathResolutionPlayer("gunner", True, True, current_role="normal_villager", current_alignment="VILLAGER", team="VILLAGER"),
        "target": DeathResolutionPlayer("target", True, True, current_role="normal_villager", current_alignment="VILLAGER", team="VILLAGER", seat=3),
    }
    queue = DeathQueue()
    death = create_night_kill_event("converter", "gunner", metadata={"killer_power_id": "gun_kill", "round_number": 1})
    queue.enqueue(death)
    result = DeathResolver().resolve(
        queue=queue,
        players=players,
        converter_choices={"converter": "target"},
    )
    assert result.updated_players["target"].current_role == "normal_mafia"


def _undertaker_state(round_number=0):
    return RuntimeGameState(
        game_id="game",
        room_code="ROOM",
        phase_state=PhaseState(GamePhase.VICTORY_CHECK, round_number),
        mode="extended",
        ruleset_version="1.2.0",
        role_config_version="1.0.0",
        mode_version="1.0.0",
        players={
            "undertaker": RuntimePlayerState(
                player_id="undertaker", display_name="Undertaker", seat=0,
                alive=False, in_game=True, current_role="undertaker",
                original_role="undertaker", current_alignment="VILLAGER", team="VILLAGER",
                statuses={"undertaker_return_round": round_number + 1}, role_history=[],
            )
        },
    )


def test_undertaker_returns_on_scheduled_round():
    state = _undertaker_state(3)
    state.players["undertaker"].statuses["undertaker_return_round"] = 4
    transition = GameOrchestrator(state).start_next_day()
    assert transition.new_round_number == 4
    assert state.players["undertaker"].alive is True
    assert state.players["undertaker"].statuses["undertaker_return_used"] is True


def test_undertaker_does_not_return_twice():
    state = _undertaker_state(3)
    state.players["undertaker"].statuses = {"undertaker_return_round": 4, "undertaker_return_used": True}
    GameOrchestrator(state).start_next_day()
    assert state.players["undertaker"].alive is False
