from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from app.engine.day_interruption import DayInterruptionKind, DayInterruptionRequest
from app.engine.game_orchestrator import _build_victory_players
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.victory_resolution import VictoryOutcome, VictoryResolver
from app.services.day_interruption_application_service import (
    DayInterruptionApplicationService,
    DayInterruptionApplicationServiceError,
)


def fake_evaluate_victory_after_elimination(state):
    players = _build_victory_players(state)
    evaluation = VictoryResolver().resolve(
        players=players,
        starting_core_players=state.starting_core_players,
    )
    if evaluation.outcome in {
        VictoryOutcome.VILLAGER_WIN,
        VictoryOutcome.MAFIA_WIN,
    }:
        state.phase_state = PhaseState(
            GamePhase.GAME_OVER, state.phase_state.round_number
        )
        return {"outcome": evaluation.outcome.value}
    return None


def make_state():
    state = RuntimeGameState(
        game_id="game-interruption-test",
        room_code="INT1",
        phase_state=PhaseState(GamePhase.DAY, 2),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
        starting_core_players=3,
    )
    state.players["king"] = RuntimePlayerState(
        player_id="king", display_name="King", seat=1, alive=True, in_game=True,
        current_role="king", original_role="king", current_alignment="VILLAGER",
        team="VILLAGER", powers={"king_elimination": {"uses_remaining": 0}},
        role_history=[{"role": "king"}],
    )
    state.players["sb"] = RuntimePlayerState(
        player_id="sb", display_name="SB", seat=2, alive=True, in_game=True,
        current_role="suicide_bomber", original_role="suicide_bomber",
        current_alignment="MAFIA", team="GROUP_MAFIA",
        powers={"suicide_bomber": {"uses_remaining": 0}},
    )
    state.players["target"] = RuntimePlayerState(
        player_id="target", display_name="Target", seat=3, alive=True, in_game=True,
        current_role="normal_villager", original_role="normal_villager",
        current_alignment="VILLAGER", team="VILLAGER",
    )
    state.day_vote_state.round_number = 2
    state.day_vote_state.active_stage = "FINAL"
    state.day_vote_state.final_candidate_ids = ("target",)
    return state


def register(service, request):
    service.register_request(request)


def test_king_resolution_kills_target_transforms_king_and_starts_night(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )

    service.persistence = MagicMock()
    register(service, DayInterruptionRequest("a1", "king", DayInterruptionKind.KING, "target", 1.0))
    response = service.resolve_pending()

    assert response.resolution.winning_request_id == "a1"
    assert state.phase_state.phase == GamePhase.NIGHT
    assert state.players["target"].alive is False
    assert state.players["king"].alive is True
    assert state.players["king"].current_role == "normal_villager"
    assert state.players["king"].current_alignment == "VILLAGER"
    assert state.players["king"].team == "VILLAGER"
    assert state.players["king"].powers == {}
    assert state.day_vote_state.active_stage is None
    assert state.metadata["day_interruption_resolved"]["request_id"] == "a1"
    service.persistence.record_player_killed.assert_called_once()
    service.persistence.record_player_transformed.assert_called_once()


def test_suicide_bomber_resolution_kills_bomber_and_target(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )

    service.persistence = MagicMock()
    register(service, DayInterruptionRequest("a2", "sb", DayInterruptionKind.SUICIDE_BOMBER, "target", 1.0))
    response = service.resolve_pending()

    assert response.resolution.winning_request_id == "a2"
    assert state.phase_state.phase == GamePhase.NIGHT
    assert state.players["sb"].alive is False
    assert state.players["target"].alive is False
    assert state.players["target"].death_info["cause"] == "SUICIDE_BOMBER"
    assert service.persistence.record_player_killed.call_count == 2
    service.persistence.record_player_transformed.assert_not_called()



def test_suicide_bomber_targeting_king_kills_only_bomber(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )
    register(service, DayInterruptionRequest("king-sb", "sb", DayInterruptionKind.SUICIDE_BOMBER, "king", 1.0))
    response = service.resolve_pending()

    assert response.resolution.winning_request_id == "king-sb"
    assert state.players["sb"].alive is False
    assert state.players["king"].alive is True
    assert service.persistence.record_player_killed.call_count == 1


def test_suicide_bomber_targeting_joker_kills_only_bomber(monkeypatch):
    state = make_state()
    state.players["target"].current_role = "joker"
    state.players["target"].original_role = "joker"
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )
    register(service, DayInterruptionRequest("joker-sb", "sb", DayInterruptionKind.SUICIDE_BOMBER, "target", 1.0))
    service.resolve_pending()

    assert state.players["sb"].alive is False
    assert state.players["target"].alive is True
    assert service.persistence.record_player_killed.call_count == 1


@pytest.mark.parametrize("protection_power", [
    "protect",
    "save",
    "bodyguard_protect",
    "save_once",
])
def test_suicide_bomber_target_saved_last_night_kills_only_bomber(monkeypatch, protection_power):
    state = make_state()
    state.players["target"].statuses = {"protected_last_night": True}
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )
    # The protection_power parameter documents the four supported saving
    # sources; the application layer consumes the common protected-last-night
    # marker produced by NightResolutionService for all of them.
    assert protection_power in {"protect", "save", "bodyguard_protect", "save_once"}
    register(service, DayInterruptionRequest(
        f"saved-{protection_power}", "sb", DayInterruptionKind.SUICIDE_BOMBER, "target", 1.0
    ))
    service.resolve_pending()

    assert state.players["sb"].alive is False
    assert state.players["target"].alive is True
    assert service.persistence.record_player_killed.call_count == 1


def test_suicide_bomber_can_kill_king_after_king_activated_as_normal_villager(monkeypatch):
    state = make_state()
    state.players["king"].current_role = "normal_villager"
    state.players["king"].current_alignment = "VILLAGER"
    state.players["king"].team = "VILLAGER"
    state.players["king"].powers = {}
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )
    register(service, DayInterruptionRequest("activated-king-sb", "sb", DayInterruptionKind.SUICIDE_BOMBER, "king", 1.0))
    service.resolve_pending()

    assert state.players["sb"].alive is False
    assert state.players["king"].alive is False
    assert service.persistence.record_player_killed.call_count == 2


def test_simultaneous_king_and_sb_waits_for_god(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    register(service, DayInterruptionRequest("a1", "king", DayInterruptionKind.KING, "target", 1.0))
    register(service, DayInterruptionRequest("a2", "sb", DayInterruptionKind.SUICIDE_BOMBER, "target", 1.0))

    response = service.resolve_pending()

    assert response.resolution.requires_god_decision is True
    assert state.phase_state.phase == GamePhase.DAY
    assert state.metadata["day_interruption_pending"] is True
    assert state.players["target"].alive is True
    service.persistence.record_player_killed.assert_not_called()


def test_god_can_resolve_simultaneous_interruption(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state
        def evaluate_victory_after_elimination(self):
            return fake_evaluate_victory_after_elimination(self.state)
        def start_night(self):
            self.state.phase_state = PhaseState(GamePhase.NIGHT, self.state.phase_state.round_number)

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )
    service.persistence = MagicMock()

    register(service, DayInterruptionRequest("a1", "king", DayInterruptionKind.KING, "target", 1.0))
    register(service, DayInterruptionRequest("a2", "sb", DayInterruptionKind.SUICIDE_BOMBER, "target", 1.0))
    service.resolve_pending()

    response = service.resolve_with_god_decision("a1")

    assert response.resolution.winning_request_id == "a1"
    assert state.phase_state.phase == GamePhase.NIGHT
    assert state.players["target"].alive is False
    assert state.players["king"].current_role == "normal_villager"
    assert state.players["sb"].alive is True


def test_day_vote_application_service_blocks_during_pending_interruption():
    from app.services.day_vote_application_service import DayVoteApplicationService, DayVoteApplicationServiceError

    state = make_state()
    state.metadata["day_interruption_pending"] = True
    service = DayVoteApplicationService(session=MagicMock(), state=state)

    with pytest.raises(DayVoteApplicationServiceError, match="interruption"):
        service.start_top_group()


def test_dead_interruption_actor_is_reconciled_and_clears_pending_state():
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    register(
        service,
        DayInterruptionRequest(
            "dead-king-request",
            "king",
            DayInterruptionKind.KING,
            "target",
            1.0,
        ),
    )
    state.players["king"].alive = False

    cancelled = service.reconcile_requests_after_state_change()

    assert cancelled == ("dead-king-request",)
    assert "day_interruption_requests" not in state.metadata
    assert "day_interruption_pending" not in state.metadata
    assert service._load_requests() == ()


def test_resolution_failure_restores_runtime_state(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)

    class FakeGameApplicationService:
        def __init__(self, session, state):
            self.state = state

        def evaluate_victory_after_elimination(self):
            return None

        def start_night(self):
            self.state.phase_state = PhaseState(
                GamePhase.NIGHT,
                self.state.phase_state.round_number,
            )

    monkeypatch.setattr(
        "app.services.day_interruption_application_service.GameApplicationService",
        FakeGameApplicationService,
    )

    service.persistence = MagicMock()
    register(
        service,
        DayInterruptionRequest(
            "rollback-king",
            "king",
            DayInterruptionKind.KING,
            "target",
            1.0,
        ),
    )

    snapshot = deepcopy(state)

    def fail_after_death(*args, **kwargs):
        raise RuntimeError("simulated persistence failure")

    service.persistence.record_player_killed.side_effect = fail_after_death

    with pytest.raises(RuntimeError, match="simulated persistence failure"):
        service.resolve_pending()

    assert state == snapshot
    assert state.players["target"].alive is True
    assert state.players["king"].current_role == "king"
    assert state.phase_state.phase == GamePhase.DAY
    assert state.metadata["day_interruption_requests"] == [
        {
            "request_id": "rollback-king",
            "actor_id": "king",
            "kind": "KING",
            "target_id": "target",
            "accepted_at": 1.0,
        }
    ]
    assert state.metadata["day_interruption_pending"] is True


def test_god_decision_failure_restores_runtime_state(monkeypatch):
    state = make_state()
    session = MagicMock()
    service = DayInterruptionApplicationService(session=session, state=state)
    service.persistence = MagicMock()

    register(
        service,
        DayInterruptionRequest(
            "rollback-king",
            "king",
            DayInterruptionKind.KING,
            "target",
            1.0,
        ),
    )
    register(
        service,
        DayInterruptionRequest(
            "rollback-sb",
            "sb",
            DayInterruptionKind.SUICIDE_BOMBER,
            "target",
            1.0,
        ),
    )

    service.resolve_pending()
    snapshot = deepcopy(state)

    service.persistence.record_player_killed.side_effect = RuntimeError(
        "simulated god-decision persistence failure"
    )

    with pytest.raises(
        RuntimeError,
        match="simulated god-decision persistence failure",
    ):
        service.resolve_with_god_decision("rollback-king")

    assert state == snapshot
    assert state.phase_state.phase == GamePhase.DAY
    assert state.players["target"].alive is True
    assert state.players["king"].current_role == "king"
    assert state.players["sb"].alive is True
    assert state.metadata["day_interruption_pending"] is True
