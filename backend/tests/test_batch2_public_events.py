from types import SimpleNamespace

from app.realtime.events import public_event_payload


class _FakeEvent:
    id = "event-public"
    game_id = "game-123"
    event_type = "PLAYER_JOINED"
    round_number = 0
    phase = "LOBBY"
    actor_id = None
    target_id = "player-123"
    data = {"display_name": "Alice", "seat": 1, "role_id": "secret-role"}


def test_lamb_role_reveal_is_publicly_serialized():
    event = SimpleNamespace(
        id="e1", game_id="g1", event_type="LAMB_ROLE_REVEAL", round_number=0,
        phase="DAY", actor_id="lamb", target_id="target",
        data={"revealed_role": "cop"},
    )
    payload = public_event_payload(event)
    assert payload["data"] == {"revealed_role": "cop"}
    assert payload["target_id"] == "target"


class _FakeBlockedEvent:
    id = "event-blocked"
    game_id = "game-1"
    event_type = "ACTION_BLOCKED"
    round_number = 1
    phase = "NIGHT"
    actor_id = "player-a"
    target_id = "player-b"
    data = {"action_id": "a1", "action_kind": "NIGHT_POWER", "power_id": "doctor", "target_ids": ["player-b"], "reason": "Power is unavailable."}


def test_action_blocked_payload_contains_no_private_actor_or_target_ids():
    payload = public_event_payload(_FakeBlockedEvent())
    assert payload["actor_id"] is None
    assert payload["target_id"] is None
    assert payload["data"] == {}


def test_private_action_blocked_is_routed_only_to_actor(monkeypatch):
    import asyncio
    from app.realtime import events as realtime_events

    emitted = []

    async def fake_emit(event_name, payload, *, room):
        emitted.append((event_name, payload, room))

    monkeypatch.setattr(realtime_events, "_safe_emit", fake_emit)
    asyncio.run(realtime_events.publish_game_event(_FakeBlockedEvent()))

    assert len(emitted) == 1
    assert emitted[0][0] == "game_event"
    assert emitted[0][2] == "player:player-a"


def test_public_event_still_uses_game_room(monkeypatch):
    import asyncio
    from app.realtime import events as realtime_events

    emitted = []

    async def fake_emit(event_name, payload, *, room):
        emitted.append(room)

    monkeypatch.setattr(realtime_events, "_safe_emit", fake_emit)
    asyncio.run(realtime_events.publish_game_event(_FakeEvent()))

    assert emitted == ["game:game-123"]


def test_dead_roles_revealed_is_public_and_contains_only_role_summary():
    event = SimpleNamespace(
        id="dead-roles",
        game_id="g1",
        event_type="DEAD_ROLES_REVEALED",
        round_number=2,
        phase="NIGHT",
        actor_id="speaker",
        target_id=None,
        data={"dead_roles": ["cop", "jester"], "dead_role_counts": {"cop": 1, "jester": 1}},
    )
    payload = public_event_payload(event)
    assert payload["actor_id"] == "speaker"
    assert payload["target_id"] is None
    assert payload["data"] == {
        "dead_roles": ["cop", "jester"],
        "dead_role_counts": {"cop": 1, "jester": 1},
    }


def test_player_killed_public_payload_preserves_king_elimination_cause():
    event = SimpleNamespace(
        id="king-kill", game_id="g1", event_type="PLAYER_KILLED", round_number=2,
        phase="DAY", actor_id="king", target_id="target",
        data={"death_info": {"cause": "KING_ELIMINATION"}},
    )
    payload = public_event_payload(event)
    assert payload["data"] == {"death_cause": "KING_ELIMINATION"}


def test_player_killed_public_payload_preserves_lamb_sacrifice_cause():
    event = SimpleNamespace(
        id="lamb-death", game_id="g1", event_type="PLAYER_KILLED", round_number=2,
        phase="DAY", actor_id="lamb", target_id="lamb",
        data={"death_info": {"cause": "SACRIFICE"}},
    )
    payload = public_event_payload(event)
    assert payload["data"] == {"death_cause": "SACRIFICE"}


def test_dead_roles_revealed_payload_is_suitable_for_persistent_history():
    event = SimpleNamespace(
        id="dead-roles-history",
        game_id="g1",
        event_type="DEAD_ROLES_REVEALED",
        round_number=3,
        phase="MORNING",
        actor_id="speaker",
        target_id=None,
        data={"dead_roles": ["group_mafia", "cop"], "dead_role_counts": {"group_mafia": 1, "cop": 1}},
    )
    payload = public_event_payload(event)
    assert payload["data"]["dead_roles"] == ["group_mafia", "cop"]
    assert payload["data"]["dead_role_counts"] == {"group_mafia": 1, "cop": 1}
