from app.config import load_role_configuration
from app.engine.action_resolution import ActionResolver, ResolutionContext
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, Phase, ResolutionOutcome
from app.engine.types import ActionIntent


def make_ctx(actor_role, power, *, target_role="normal_villager", target_alive=True, target_alignment="VILLAGER", target_team="VILLAGER", target_powers=None):
    actor_power = {power: {"enabled": True, "kind": "ACTIVE", "usage": "ONCE", "uses_remaining": 1}}
    players = {
        "actor": ValidationPlayer("actor", True, True, "CONNECTED", actor_role, actor_power),
        "target": ValidationPlayer("target", target_alive, True, "CONNECTED", target_role, target_powers or {}),
    }
    states = {
        "actor": {"current_role": actor_role, "original_role": actor_role, "current_alignment": "VILLAGER", "team": "VILLAGER", "powers": actor_power, "statuses": {}, "role_history": []},
        "target": {"current_role": target_role, "original_role": target_role, "current_alignment": target_alignment, "team": target_team, "powers": target_powers or {}, "statuses": {}, "alive": target_alive, "death_info": None if target_alive else {"cause": "NIGHT_KILL"}, "role_history": []},
    }
    return ResolutionContext(ValidationContext(Phase.NIGHT, 1, False, players), states, load_role_configuration())


def resolve(ctx, power, targets=("target",)):
    return ActionResolver().resolve(ActionIntent("actor", ActionKind.NIGHT_POWER, power, tuple(targets)), ctx)


def test_speaker_dead_role_request_is_limited_and_targetless():
    ctx = make_ctx("speaker", "dead_role_request")
    r = resolve(ctx, "dead_role_request", ())
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.effects[0].effect_type == "DEAD_ROLE_REQUEST"
    assert r.effects[0].data["reveal_at_morning"] is True
    assert r.effects[0].data["private_to_actor"] is False
    assert r.updated_player_states["actor"]["powers"]["dead_role_request"]["uses_remaining"] == 0


def test_hypnotist_creates_pending_next_statement_obligation():
    r = resolve(make_ctx("hypnotist", "force_role_reveal", target_role="doctor"), "force_role_reveal")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.result.message == "Role reveal forced for the target's next qualifying statement."
    assert r.effects[0].effect_type == "HYPNOTIST_REVEAL_PENDING"
    assert r.updated_player_states["target"]["statuses"]["hypnotist_pending_reveal"]["max_words"] == 20


def test_coroner_can_inspect_only_dead_target():
    r = resolve(make_ctx("coroner", "inspect_dead_role", target_role="cop", target_alive=False), "inspect_dead_role")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.result.message == "Role: cop."
    assert r.effects[0].data["private_to_actor"] is True


def test_doppelganger_does_not_copy_daytime_powers():
    target_powers = {
        "king_elimination": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None},
        "check_alignment": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None},
    }
    r = resolve(make_ctx("doppelganger", "copy_dead_villager", target_role="king", target_alive=False, target_powers=target_powers), "copy_dead_villager")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert "king_elimination" not in r.updated_player_states["actor"]["powers"]
    assert "check_alignment" in r.updated_player_states["actor"]["powers"]


def test_doppelganger_rejects_dead_mafia_even_if_role_is_available():
    r = resolve(make_ctx("doppelganger", "copy_dead_villager", target_role="godfather", target_alive=False, target_alignment="MAFIA", target_team="GROUP_MAFIA"), "copy_dead_villager")
    assert r.result.outcome == ResolutionOutcome.INVALID


def test_shapeshifter_copies_dead_group_mafia_and_joins_group():
    target_powers = {"frame": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}}
    r = resolve(make_ctx("shapeshifter", "copy_dead_group_mafia", target_role="framer", target_alive=False, target_alignment="MAFIA", target_team="GROUP_MAFIA", target_powers=target_powers), "copy_dead_group_mafia")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["actor"]["current_role"] == "framer"
    assert r.updated_player_states["actor"]["team"] == "GROUP_MAFIA"
    assert "frame" in r.updated_player_states["actor"]["powers"]


def test_role_copy_inherits_relevant_target_statuses():
    target_powers = {"check_alignment": {"enabled": True, "kind": "ACTIVE", "usage": "REPEATABLE", "uses_remaining": None}}
    ctx = make_ctx("doppelganger", "copy_dead_villager", target_role="cop", target_alive=False, target_powers=target_powers)
    ctx.player_states["target"]["statuses"] = {"checked_mafia": True, "some_runtime_status": "kept"}
    r = resolve(ctx, "copy_dead_villager")
    assert r.result.outcome == ResolutionOutcome.SUCCESS
    assert r.updated_player_states["actor"]["statuses"]["checked_mafia"] is True
    assert r.updated_player_states["actor"]["statuses"]["some_runtime_status"] == "kept"
