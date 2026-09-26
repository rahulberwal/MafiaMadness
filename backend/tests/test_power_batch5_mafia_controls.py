from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def ctx(role, power, target_role="normal_villager", target_alignment="VILLAGER", target_alive=True, target_statuses=None, target_powers=None):
    actor_power = {power: {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}}
    if power in {"brainwash", "corrupt"}:
        actor_power[power] = {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}
    if power == "silence_day":
        actor_power[power] = {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}
    players = {
        "actor": ValidationPlayer("actor", True, True, "CONNECTED", role, actor_power),
        "target": ValidationPlayer("target", target_alive, True, "CONNECTED", target_role, target_powers or {}),
    }
    states = {
        "actor": {"current_role": role, "original_role": role, "current_alignment": "MAFIA", "team": "GROUP_MAFIA", "powers": actor_power, "statuses": {}},
        "target": {"current_role": target_role, "original_role": target_role, "current_alignment": target_alignment, "team": "VILLAGER", "powers": target_powers or {}, "statuses": target_statuses or {}, "alive": target_alive},
    }
    return ResolutionContext(
        validation_context=ValidationContext(Phase.NIGHT, 1, True, players),
        player_states=states,
        role_config=load_role_configuration(),
    )


def resolve(role, power, target_role="normal_villager", **kwargs):
    c = ctx(role, power, target_role=target_role, **kwargs)
    return ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, power, () if power == "silence_day" else ("target",)), c)


def test_cat_mute_creates_next_day_message_and_status():
    r = resolve("cat", "mute")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.effects[0].effect_type == "PLAYER_MUTED"
    assert r.updated_player_states["target"]["statuses"]["muted_until_round"] == 2
    assert r.updated_player_states["target"]["statuses"]["private_notifications"][-1]["type"] == "MUTED"
    assert "muted" in r.updated_player_states["target"]["statuses"]["private_notifications"][-1]["message"].lower()
    assert "muted" in r.result.message.lower()


def test_librarian_silence_day_is_global_and_targetless():
    r = resolve("librarian", "silence_day")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.effects[0].effect_type == "VILLAGE_SILENCED"
    assert r.effects[0].data["silenced_until_round"] == 2


def test_brainwash_permanently_disables_target_powers():
    target_powers = {
        "protect": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None},
        "morning_announcement": {"enabled": True, "kind": "PASSIVE", "usage": "PASSIVE", "uses_remaining": None},
    }
    r = resolve("brainwasher", "brainwash", target_role="doctor", target_powers=target_powers)
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["target"]["powers"]["protect"]["enabled"] is False
    assert r.updated_player_states["target"]["statuses"]["brainwashed"] is True


def test_brainwash_speaker_keeps_passive_announcement():
    target_powers = {
        "dead_role_request": {"enabled": True, "kind": "ACTIVE", "usage": "LIMITED", "uses_remaining": 2},
        "morning_announcement": {"enabled": True, "kind": "PASSIVE", "usage": "PASSIVE", "uses_remaining": None},
    }
    r = resolve("brainwasher", "brainwash", target_role="speaker", target_powers=target_powers)
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["target"]["powers"]["dead_role_request"]["enabled"] is False
    assert r.updated_player_states["target"]["powers"]["morning_announcement"]["enabled"] is True


def test_corrupt_links_corruptor_and_target():
    r = resolve("corruptor", "corrupt")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["actor"]["statuses"]["corrupt_target_id"] == "target"
    assert r.updated_player_states["target"]["statuses"]["corrupted_by"] == "actor"


def test_framer_marks_target_for_investigation_and_sends_taken_message():
    r = resolve("framer", "frame", target_role="doctor")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["target"]["statuses"]["framed"] is True
    assert r.effects[0].data["message"] == "Taken"


def test_framer_privately_notifies_target_with_taken():
    r = resolve("framer", "frame", target_role="doctor")
    notifications = r.updated_player_states["target"]["statuses"]["private_notifications"]
    assert notifications[-1]["type"] == "FRAMED"
    assert notifications[-1]["message"] == "Taken"


def test_role_block_privately_notifies_drunk_target():
    r = resolve("alcoholic", "role_block", target_role="doctor")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    notifications = r.updated_player_states["target"]["statuses"]["private_notifications"]
    assert notifications[-1]["type"] == "DRUNK"
    assert "drunk" in notifications[-1]["message"].lower()


def test_give_gun_privately_notifies_gun_recipient():
    r = resolve("arms_dealer", "give_gun", target_role="normal_villager")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    notifications = r.updated_player_states["target"]["statuses"]["private_notifications"]
    assert notifications[-1]["type"] == "GUN_GRANTED"
    assert "gun" in notifications[-1]["message"].lower()


def test_framed_target_appears_mafia_to_alignment_check():
    c = ctx("cop", "check_alignment", target_role="doctor", target_statuses={"framed": True})
    r = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "check_alignment", ("target",)), c)
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.result.message == "Alignment: MAFIA."


def test_arms_dealer_grants_temporary_gun_power():
    r = resolve("arms_dealer", "give_gun")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    gun = r.updated_player_states["target"]["powers"]["gun_kill"]
    assert gun["enabled"] is True
    assert gun["uses_remaining"] == 1
    assert gun["usage"] == "ONCE"


def test_gun_kill_creates_normal_night_kill_effect():
    gun = {"gun_kill": {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1, "granted_by": "dealer"}}
    c = ctx("normal_villager", "gun_kill", target_powers={}, target_role="doctor")
    c.player_states["actor"]["powers"] = gun
    c.validation_context.players["actor"] = ValidationPlayer("actor", True, True, "CONNECTED", "normal_villager", gun)
    r = ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, "gun_kill", ("target",)), c)
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.effects[0].effect_type == "NIGHT_KILL_ATTEMPT"
    assert r.effects[0].data["killer_power_id"] == "gun_kill"

from app.engine.death_queue import DeathQueue, FinalizedDeath
from app.engine.death_triggers import DeathTriggerContext, build_default_registry
from app.engine.enums import DeathCause


def test_corruptor_death_kills_linked_target():
    players = {
        "corruptor": {"current_role": "corruptor", "alive": False, "in_game": True, "team": "GROUP_MAFIA", "statuses": {"corrupt_target_id": "target"}, "powers": {}},
        "target": {"current_role": "doctor", "alive": True, "in_game": True, "team": "VILLAGER", "statuses": {"corrupted": True, "corrupted_by": "corruptor"}, "powers": {}},
    }
    q = DeathQueue()
    death = FinalizedDeath(victim_id="corruptor", cause=DeathCause.NIGHT_KILL, primary_source_id="killer", contributing_source_ids=(), successful_kill=True, prevented=False, metadata={})
    results = build_default_registry().run(death, DeathTriggerContext(players=players, death_queue=q, converter_choices={}))
    assert any(r.triggered for r in results)
    assert q.pending_count() == 1
    assert q.state.pending[0].victim_id == "target"


def test_brainwash_on_joker_has_no_effect_without_revealing_role():
    r = resolve("brainwasher", "brainwash", target_role="joker", target_powers={})
    assert r.result.outcome == ResolutionOutcome.NO_EFFECT
    assert r.result.message == "This action has no effect on that target."
    assert r.result.blocked_targets == ()
    assert r.updated_player_states["actor"]["powers"]["brainwash"]["uses_remaining"] == 0
    assert r.updated_player_states["target"]["powers"] == {}
