from fastapi.testclient import TestClient

from app.main import app
from app.runtime import runtime_game_registry

client = TestClient(app)


def _create_round_one_day_with_survivor():
    created = client.post("/games", json={"mode": "normal"}).json()
    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    roles = [
        "godfather",
        "assassin",
        "survivor",
        "normal_villager",
        "normal_villager",
        "normal_villager",
        "normal_villager",
        "normal_villager",
    ]
    assert client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    ).status_code == 200
    assert client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": join["player_id"], "role_id": role}
                for join, role in zip(joins, roles)
            ],
        },
    ).status_code == 200

    room = created["room_code"]
    god = created["god_token"]
    for path in ("start-night", "start-morning", "start-victory-check"):
        response = client.post(f"/games/{room}/god/{path}", json={"god_token": god})
        assert response.status_code == 200
    response = client.post(
        f"/games/{room}/god/resolve-victory-check",
        json={"god_token": god},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 1
    return created, joins


def test_survivor_replacement_api_updates_final_candidates_and_consumes_power():
    created, joins = _create_round_one_day_with_survivor()
    room = created["room_code"]
    god = created["god_token"]
    survivor = joins[2]
    replacement = joins[3]

    response = client.post(
        f"/games/{room}/god/day-vote/start-top-group",
        json={"god_token": god},
    )
    assert response.status_code == 200

    # All living players vote for the Survivor, making the Survivor the unique top candidate.
    for join in joins:
        response = client.post(
            f"/games/{room}/vote",
            json={
                "reconnect_token": join["reconnect_token"],
                "stage": "TOP_GROUP",
                "target_id": survivor["player_id"],
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{room}/god/day-vote/resolve-top-group",
        json={"god_token": god},
    )
    assert response.status_code == 200
    assert response.json()["top_group_ids"] == [survivor["player_id"]]

    response = client.post(
        f"/games/{room}/survivor-replacement",
        json={
            "reconnect_token": survivor["reconnect_token"],
            "replacement_id": replacement["player_id"],
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["survivor_id"] == survivor["player_id"]
    assert data["replacement_id"] == replacement["player_id"]
    assert data["final_candidate_ids"] == [replacement["player_id"]]

    state = runtime_game_registry.get(created["id"])
    assert state.day_vote_state.survivor_replacement_used is True
    assert state.players[survivor["player_id"]].powers["replace_final_vote_slot"]["uses_remaining"] == 0
    assert state.players[survivor["player_id"]].powers["replace_final_vote_slot"]["enabled"] is False


def test_survivor_replacement_api_rejects_round_zero():
    created = client.post("/games", json={"mode": "normal"}).json()
    join = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "Survivor"},
    ).json()

    # The role is not yet assigned, but the endpoint must still reject Round 0
    # before any mutation can occur.
    response = client.post(
        f"/games/{created['room_code']}/survivor-replacement",
        json={
            "reconnect_token": join["reconnect_token"],
            "replacement_id": join["player_id"],
        },
    )
    assert response.status_code == 409
    assert "Round 0" in response.json()["detail"]
