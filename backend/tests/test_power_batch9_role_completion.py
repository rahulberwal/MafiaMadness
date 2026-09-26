from copy import deepcopy

from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import DeathResolutionPlayer, DeathResolver, create_night_kill_event
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent
from app.services.night_resolution_service import NightResolutionService

ROLE_CONFIG = load_role_configuration()


def _power(power_id, usage="REPEATABLE", uses=None):
    return {power_id: {"enabled": True, "kind": "ACTIVE", "usage": usage, "uses_remaining": uses if uses is not None else (None if usage == "REPEATABLE" else 1)}}


def _context(actor_role, actor_power, target_role="normal_villager", target_statuses=None):
    actor_powers = deepcopy(actor_power)
    players = {
        "actor": ValidationPlayer("actor", True, True, "CONNECTED", actor_role, actor_powers),
        "target": ValidationPlayer("target", True, True, "CONNECTED", target_role, {}),
    }
    states = {
        "actor": {"player_id": "actor", "current_role": actor_role, "original_role": actor_role,
                   "current_alignment": "MAFIA" if actor_role in {"brainwasher", "corruptor", "framer", "assassin"} else "VILLAGER",
                   "team": "GROUP_MAFIA" if actor_role in {"brainwasher", "corruptor", "framer"} else ("MAFIA_OUTSIDER" if actor_role == "assassin" else "VILLAGER"),
                   "powers": actor_powers, "statuses": {}, "alive": True, "in_game": True},
        "target": {"player_id": "target", "current_role": target_role, "original_role": target_role,
                   "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": {},
                   "statuses": deepcopy(target_statuses or {}), "alive": True, "in_game": True},
    }
    return ResolutionContext(validation_context=ValidationContext(Phase.NIGHT, 1, True, players), player_states=states, role_config=ROLE_CONFIG)


def test_assassin_has_real_solo_kill_power_in_configuration():
    role = next(role for role in ROLE_CONFIG.roles if role.id == "assassin")
    assert "assassin_kill" in role.active_powers


def test_assassin_kill_produces_normal_night_kill_effect():
    result = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "assassin_kill", ("target",)), _context("assassin", _power("assassin_kill")))
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert result.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert result.effects[0].data["killer_power_id"] == "assassin_kill"


def test_armorer_cannot_save_same_player_twice():
    resolver = ActionResolver()
    first = resolver.resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "save_once", ("target",)), _context("armorer", _power("save_once")))
    assert first.result.outcome == ResolutionOutcome.SUCCESS
    assert first.updated_player_states["target"]["statuses"]["armorer_saved"] is True
    second = resolver.resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "save_once", ("target",)), _context("armorer", _power("save_once"), target_statuses={"armorer_saved": True}))
    assert second.result.outcome == ResolutionOutcome.NO_EFFECT


def test_shogun_retaliates_against_successful_brainwasher():
    result = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "brainwash", ("target",)), _context("brainwasher", _power("brainwash"), target_role="shogun"))
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    assert any(effect.effect_type == "SHOGUN_RETALIATION" for effect in result.effects)


def test_shogun_retaliation_kills_attacker_in_night_resolution():
    state = RuntimeGameState(
        game_id="g", room_code="R", phase_state=PhaseState(GamePhase.NIGHT, 1),
        mode="extended", ruleset_version="1.2.0", role_config_version="1.0.0", mode_version="1.0.0",
        players={
            "actor": RuntimePlayerState("actor", "Brainwasher", 1, current_role="brainwasher", current_alignment="MAFIA", team="GROUP_MAFIA", powers=_power("brainwash")),
            "target": RuntimePlayerState("target", "Shogun", 2, current_role="shogun", current_alignment="VILLAGER", team="VILLAGER"),
        },
    )
    resolution = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "brainwash", ("target",)), _context("brainwasher", _power("brainwash"), target_role="shogun"))
    state.players["actor"].powers = resolution.updated_player_states["actor"]["powers"]
    state.players["target"].powers = resolution.updated_player_states["target"]["powers"]
    NightResolutionService(state).resolve((resolution,))
    assert state.players["actor"].alive is False
    assert state.players["target"].alive is True


def test_sergeant_disables_kill_after_two_innocent_villager_kills():
    sergeant = DeathResolutionPlayer("sergeant", True, True, seat=1, current_role="sergeant", current_alignment="VILLAGER", team="VILLAGER", powers={"sergeant_kill": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}})
    v1 = DeathResolutionPlayer("v1", True, True, seat=2, current_role="doctor", current_alignment="VILLAGER", team="VILLAGER")
    v2 = DeathResolutionPlayer("v2", True, True, seat=3, current_role="normal_villager", current_alignment="VILLAGER", team="VILLAGER")
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("v1", "sergeant", metadata={"killer_power_id": "sergeant_kill"}))
    queue.enqueue(create_night_kill_event("v2", "sergeant", metadata={"killer_power_id": "sergeant_kill"}))
    result = DeathResolver().resolve(queue, {"sergeant": sergeant, "v1": v1, "v2": v2})
    assert result.updated_players["sergeant"].statuses["sergeant_innocent_kills"] == 2
    assert result.updated_players["sergeant"].powers["sergeant_kill"]["enabled"] is False


def test_sergeant_does_not_count_mafia_or_neutral_kills():
    sergeant = DeathResolutionPlayer("sergeant", True, True, current_role="sergeant", current_alignment="VILLAGER", team="VILLAGER", powers={"sergeant_kill": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}})
    mafia = DeathResolutionPlayer("mafia", True, True, current_role="godfather", current_alignment="MAFIA", team="GROUP_MAFIA")
    neutral = DeathResolutionPlayer("neutral", True, True, current_role="jester", current_alignment="NEUTRAL", team="NEUTRAL")
    queue = DeathQueue()
    queue.enqueue(create_night_kill_event("mafia", "sergeant", metadata={"killer_power_id": "sergeant_kill"}))
    queue.enqueue(create_night_kill_event("neutral", "sergeant", metadata={"killer_power_id": "sergeant_kill"}))
    result = DeathResolver().resolve(queue, {"sergeant": sergeant, "mafia": mafia, "neutral": neutral})
    assert result.updated_players["sergeant"].statuses.get("sergeant_innocent_kills", 0) == 0
