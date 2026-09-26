from unittest.mock import MagicMock

import pytest

from app.engine.day_vote_resolution import (
    DayVoteStage,
    FinalVoteResult,
    SurvivorReplacementResult,
    TieBreakResult,
    TopGroupResult,
)
from app.engine.enums import DeathCause
from app.engine.game_state import (
    DayVoteState,
    RuntimeGameState,
    RuntimePlayerState,
)
from app.engine.phase_transition import GamePhase, PhaseState
from app.services.day_vote_application_service import (
    DayVoteApplicationService,
    DayVoteCompletionResponse,
    DayVoteEliminationResponse,
    DayVoteSurvivorReplacementResponse,
    DayVoteApplicationServiceError,
)


def make_state(*, phase: GamePhase = GamePhase.DAY) -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="game-1",
        room_code="ABC123",
        phase_state=PhaseState(
            phase=phase,
            round_number=0,
        ),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )

    state.players["p1"] = RuntimePlayerState(
        player_id="p1",
        display_name="Player 1",
        seat=1,
        alive=True,
        in_game=True,
        current_role="normal_villager",
    )
    state.players["p2"] = RuntimePlayerState(
        player_id="p2",
        display_name="Player 2",
        seat=2,
        alive=True,
        in_game=True,
        current_role="normal_villager",
    )
    state.players["p3"] = RuntimePlayerState(
        player_id="p3",
        display_name="Player 3",
        seat=3,
        alive=True,
        in_game=True,
        current_role="normal_villager",
    )
    return state


def make_service(state: RuntimeGameState) -> DayVoteApplicationService:
    session = MagicMock()
    return DayVoteApplicationService(
        session=session,
        state=state,
    )


def stub_elimination_persistence(monkeypatch):
    persistence = MagicMock()
    persistence.record_player_eliminated.side_effect = lambda state, player_id, elimination_reason="DAY_VOTE", actor_id=None: MagicMock(
        target_id=player_id,
        event_type="PLAYER_ELIMINATED",
    )
    monkeypatch.setattr(
        "app.services.day_vote_application_service.GamePersistence",
        lambda session: persistence,
    )
    return persistence


def test_start_top_group_initializes_voting_state():
    state = make_state()
    service = make_service(state)

    response = service.start_top_group()

    assert response.game_id == "game-1"
    assert response.round_number == 0
    assert response.stage == DayVoteStage.TOP_GROUP
    assert state.day_vote_state == DayVoteState(
        round_number=0,
        active_stage="TOP_GROUP",
    )


def test_start_top_group_rejects_non_day_phase():
    state = make_state(phase=GamePhase.NIGHT)
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="only available during the day phase",
    ):
        service.start_top_group()


def test_resolve_top_group_requires_active_top_group_stage():
    state = make_state()
    state.day_vote_state.round_number = 0
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="not the active voting stage",
    ):
        service.resolve_top_group()


def test_resolve_top_group_uses_persisted_votes_and_updates_state():
    state = make_state()
    service = make_service(state)

    service.start_top_group()

    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p3", target_id="p2")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    response = service.resolve_top_group()

    assert isinstance(response.result, TopGroupResult)
    assert response.result.top_group_ids == ("p2",)
    assert response.result.vote_counts["p2"] == 2
    assert state.day_vote_state.top_group_ids == ("p2",)
    assert state.day_vote_state.active_stage is None


def test_resolve_top_group_passes_lawyer_and_pollster_state():
    state = make_state()
    state.day_vote_state.lawyer_protected_id = "p3"
    state.day_vote_state.pollster_selected_ids = ("p1", "p2")

    service = make_service(state)
    service.start_top_group()

    resolver = MagicMock()
    resolver.resolve_top_group.return_value = TopGroupResult(
        stage=DayVoteStage.TOP_GROUP,
        legal_candidate_ids=("p1", "p2"),
        vote_counts={"p1": 1, "p2": 2},
        top_group_ids=("p2",),
        complete=True,
    )
    service.resolver = resolver
    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p2", target_id="p1")
    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    service.resolve_top_group()

    kwargs = resolver.resolve_top_group.call_args.kwargs
    assert kwargs["candidate_state"].lawyer_protected_id == "p3"
    assert kwargs["candidate_state"].pollster_selected_ids == ("p1", "p2")


def test_resolve_top_group_rejects_empty_vote_stage():
    state = make_state()
    service = make_service(state)
    service.start_top_group()

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = []
    service.session.query.return_value = query

    with pytest.raises(DayVoteApplicationServiceError, match="No Top Group votes"):
        service.resolve_top_group()


def test_resolve_top_group_rejects_wrong_round_state():
    state = make_state()
    state.day_vote_state = DayVoteState(
        round_number=1,
        active_stage="TOP_GROUP",
    )
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="does not belong to the current round",
    ):
        service.resolve_top_group()


def test_start_final_requires_resolved_top_group():
    state = make_state()
    state.day_vote_state.round_number = 0
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="resolved Top Group",
    ):
        service.start_final()


def test_start_final_uses_top_group_as_final_candidates():
    state = make_state()
    service = make_service(state)
    service.start_top_group()
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None

    response = service.start_final()

    assert response.game_id == "game-1"
    assert response.round_number == 0
    assert response.stage == DayVoteStage.FINAL
    assert state.day_vote_state.active_stage == "FINAL"
    assert state.day_vote_state.final_candidate_ids == ("p1", "p2")
    assert state.day_vote_state.tie_break_candidate_ids == ()


def test_start_final_rejects_another_active_stage():
    state = make_state()
    service = make_service(state)
    service.start_top_group()
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    state.day_vote_state.active_stage = DayVoteStage.TOP_GROUP.value

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="Another daytime voting stage is already active",
    ):
        service.start_final()


def test_resolve_final_uses_persisted_votes_and_clears_stage_on_unique_result():
    state = make_state()
    service = make_service(state)
    service.start_top_group()
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    service.start_final()

    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p3", target_id="p2")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    response = service.resolve_final()

    assert isinstance(response.result, FinalVoteResult)
    assert response.result.candidate_ids == ("p1", "p2")
    assert response.result.elimination_ids == ("p2",)
    assert response.result.requires_tie_break is False
    assert state.day_vote_state.active_stage is None
    assert state.day_vote_state.tie_break_candidate_ids == ()


def test_resolve_final_moves_to_tie_break_on_final_tie():
    state = make_state()
    service = make_service(state)
    service.start_top_group()
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    service.start_final()

    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p2", target_id="p1")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    response = service.resolve_final()

    assert response.result.requires_tie_break is True
    assert response.result.tied_ids == ("p1", "p2")
    assert state.day_vote_state.active_stage == "TIE_BREAK"
    assert state.day_vote_state.tie_break_candidate_ids == ("p1", "p2")


def test_resolve_final_requires_active_final_stage():
    state = make_state()
    state.day_vote_state.round_number = 0
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="Final voting is not the active voting stage",
    ):
        service.resolve_final()


def test_start_tie_break_requires_tied_final_candidates():
    state = make_state()
    state.day_vote_state.round_number = 0
    state.day_vote_state.active_stage = DayVoteStage.TIE_BREAK.value
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="requires tied Final candidates",
    ):
        service.start_tie_break()


def test_start_tie_break_requires_active_tie_break_stage():
    state = make_state()
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="Tie-Break voting is not the active voting stage",
    ):
        service.start_tie_break()


def test_start_tie_break_uses_tied_final_candidates():
    state = make_state()
    service = make_service(state)

    service.start_top_group()
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    service.start_final()

    state.day_vote_state.active_stage = DayVoteStage.TIE_BREAK.value
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")

    response = service.start_tie_break()

    assert response.game_id == "game-1"
    assert response.round_number == 0
    assert response.stage == DayVoteStage.TIE_BREAK
    assert state.day_vote_state.active_stage == DayVoteStage.TIE_BREAK.value
    assert state.day_vote_state.tie_break_candidate_ids == ("p1", "p2")


def test_resolve_tie_break_uses_persisted_votes_and_clears_stage():
    state = make_state()
    service = make_service(state)

    state.day_vote_state.round_number = 0
    state.day_vote_state.active_stage = DayVoteStage.TIE_BREAK.value
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")

    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p3", target_id="p2")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    response = service.resolve_tie_break()

    assert isinstance(response.result, TieBreakResult)
    assert response.result.candidate_ids == ("p1", "p2")
    assert response.result.elimination_ids == ("p2",)
    assert response.result.complete is True
    assert state.day_vote_state.active_stage is None


def test_resolve_tie_break_preserves_persistent_tie_result():
    state = make_state()
    service = make_service(state)

    state.day_vote_state.round_number = 0
    state.day_vote_state.active_stage = DayVoteStage.TIE_BREAK.value
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")

    vote_a = MagicMock(voter_id="p1", target_id="p2")
    vote_b = MagicMock(voter_id="p2", target_id="p1")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = [vote_a, vote_b]
    service.session.query.return_value = query

    response = service.resolve_tie_break()

    assert response.result.tied_ids == ("p1", "p2")
    assert response.result.elimination_ids == ("p1", "p2")
    assert state.day_vote_state.active_stage is None


def test_resolve_tie_break_zero_votes_completes_without_elimination():
    state = make_state()
    service = make_service(state)

    state.day_vote_state.round_number = 0
    state.day_vote_state.active_stage = DayVoteStage.TIE_BREAK.value
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")

    query = MagicMock()
    query.filter.return_value = query
    query.all.return_value = []
    service.session.query.return_value = query

    response = service.resolve_tie_break()

    assert isinstance(response.result, TieBreakResult)
    assert response.result.candidate_ids == ("p1", "p2")
    assert response.result.elimination_ids == ()
    assert response.result.complete is True
    assert state.day_vote_state.active_stage is None


def test_resolve_tie_break_requires_active_tie_break_stage():
    state = make_state()
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="Tie-Break voting is not the active voting stage",
    ):
        service.resolve_tie_break()


def prepare_final_candidates(state: RuntimeGameState) -> None:
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None


def prepare_tie_break_candidates(state: RuntimeGameState) -> None:
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None


def test_resolve_eliminations_routes_final_voteout_through_death_resolver(monkeypatch):
    stub_elimination_persistence(monkeypatch)
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    response = service.resolve_eliminations(
        DayVoteStage.FINAL,
        ("p2",),
    )

    assert isinstance(response, DayVoteEliminationResponse)
    assert response.elimination_ids == ("p2",)
    assert response.stage == DayVoteStage.FINAL
    assert len(response.death_result.finalized_deaths) == 1
    death = response.death_result.finalized_deaths[0]
    assert death.victim_id == "p2"
    assert death.cause == DeathCause.DAY_VOTE
    assert death.successful_kill is False
    assert state.players["p2"].alive is False
    assert state.players["p2"].death_info["cause"] == DeathCause.DAY_VOTE.value
    assert state.players["p1"].alive is True


def test_resolve_eliminations_allows_persistent_tie_eliminations(monkeypatch):
    stub_elimination_persistence(monkeypatch)
    state = make_state()
    prepare_tie_break_candidates(state)
    service = make_service(state)

    response = service.resolve_eliminations(
        DayVoteStage.TIE_BREAK,
        ("p1", "p2"),
    )

    assert response.elimination_ids == ("p1", "p2")
    assert tuple(
        death.victim_id for death in response.death_result.finalized_deaths
    ) == ("p1", "p2")
    assert state.players["p1"].alive is False
    assert state.players["p2"].alive is False


def test_resolve_eliminations_allows_no_eliminations():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    response = service.resolve_eliminations(
        DayVoteStage.FINAL,
        (),
    )

    assert response.elimination_ids == ()
    assert response.death_result.finalized_deaths == ()
    assert response.death_result.effects == ()
    assert state.players["p1"].alive is True
    assert state.players["p2"].alive is True


def test_resolve_eliminations_rejects_non_candidate():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="not a candidate in the resolved voting stage",
    ):
        service.resolve_eliminations(
            DayVoteStage.FINAL,
            ("p3",),
        )


def test_resolve_eliminations_rejects_inactive_voting_stage_type():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="only be processed after Final or Tie-Break",
    ):
        service.resolve_eliminations(
            DayVoteStage.TOP_GROUP,
            ("p1",),
        )


def test_resolve_eliminations_rejects_dead_target():
    state = make_state()
    prepare_final_candidates(state)
    state.players["p2"].alive = False
    state.players["p2"].death_info = {"cause": "test"}
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="is not alive and in the game",
    ):
        service.resolve_eliminations(
            DayVoteStage.FINAL,
            ("p2",),
        )


def prepare_survivor_top_group(state: RuntimeGameState) -> None:
    state.day_vote_state.round_number = 0
    state.players["p1"].current_role = "survivor"
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    state.day_vote_state.survivor_id = None
    state.day_vote_state.survivor_replacement_used = False


def test_start_final_preserves_survivor_replacement():
    state = make_state()
    prepare_survivor_top_group(state)
    state.day_vote_state.final_candidate_ids = ("p3", "p2")
    service = make_service(state)

    response = service.start_final()

    assert response.stage == DayVoteStage.FINAL
    assert state.day_vote_state.final_candidate_ids == ("p3", "p2")


def test_apply_survivor_replacement_updates_final_candidates():
    state = make_state()
    prepare_survivor_top_group(state)
    service = make_service(state)

    response = service.apply_survivor_replacement("p1", "p3")

    assert isinstance(response, DayVoteSurvivorReplacementResponse)
    assert isinstance(response.result, SurvivorReplacementResult)
    assert response.result.original_candidate_ids == ("p1", "p2")
    assert response.result.final_candidate_ids == ("p3", "p2")
    assert response.result.survivor_id == "p1"
    assert response.result.replacement_id == "p3"
    assert state.day_vote_state.top_group_ids == ("p1", "p2")
    assert state.day_vote_state.final_candidate_ids == ("p3", "p2")
    assert state.day_vote_state.survivor_id == "p1"
    assert state.day_vote_state.survivor_replacement_used is True


def test_apply_survivor_replacement_passes_candidate_state_to_resolver():
    state = make_state()
    prepare_survivor_top_group(state)
    state.day_vote_state.lawyer_protected_id = "p3"
    state.day_vote_state.pollster_selected_ids = ("p1", "p2")
    service = make_service(state)

    resolver = MagicMock()
    resolver.apply_survivor_replacement.return_value = SurvivorReplacementResult(
        original_candidate_ids=("p1", "p2"),
        final_candidate_ids=("p3", "p2"),
        survivor_id="p1",
        replacement_id="p3",
    )
    service.resolver = resolver

    service.apply_survivor_replacement("p1", "p3")

    kwargs = resolver.apply_survivor_replacement.call_args.kwargs
    assert kwargs["top_group_ids"] == ("p1", "p2")
    assert kwargs["candidate_state"].lawyer_protected_id == "p3"
    assert kwargs["candidate_state"].pollster_selected_ids == ("p1", "p2")


def test_apply_survivor_replacement_allows_survivor_to_select_self():
    state = make_state()
    prepare_survivor_top_group(state)
    service = make_service(state)

    response = service.apply_survivor_replacement("p1", "p1")

    assert response.result.replacement_id == "p1"
    assert response.result.final_candidate_ids == ("p1", "p2")
    assert state.day_vote_state.survivor_replacement_used is True


def test_apply_survivor_replacement_rejects_second_use():
    state = make_state()
    prepare_survivor_top_group(state)
    state.day_vote_state.survivor_replacement_used = True
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="already been used",
    ):
        service.apply_survivor_replacement("p1", "p3")


def test_apply_survivor_replacement_rejects_active_voting_stage():
    state = make_state()
    prepare_survivor_top_group(state)
    state.day_vote_state.active_stage = DayVoteStage.FINAL.value
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="while a voting stage is active",
    ):
        service.apply_survivor_replacement("p1", "p3")


def test_apply_survivor_replacement_rejects_wrong_round_state():
    state = make_state()
    prepare_survivor_top_group(state)
    state.day_vote_state.round_number = 1
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="does not belong to the current round",
    ):
        service.apply_survivor_replacement("p1", "p3")


def test_apply_survivor_replacement_wraps_resolver_validation_error():
    state = make_state()
    prepare_survivor_top_group(state)
    service = make_service(state)

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="not currently the Survivor",
    ):
        service.apply_survivor_replacement("p2", "p3")


def test_complete_day_vote_processes_final_eliminations_and_clears_state(monkeypatch):
    stub_elimination_persistence(monkeypatch)
    state = make_state()
    prepare_final_candidates(state)
    state.day_vote_state.top_group_ids = ("p1", "p2")
    state.day_vote_state.lawyer_protected_id = "p3"
    state.day_vote_state.pollster_selected_ids = ("p1", "p2")
    state.day_vote_state.survivor_id = "p1"
    state.day_vote_state.survivor_replacement_used = True
    service = make_service(state)

    result = FinalVoteResult(
        stage=DayVoteStage.FINAL,
        candidate_ids=("p1", "p2"),
        vote_counts={"p1": 1, "p2": 2},
        tied_ids=(),
        elimination_ids=("p2",),
        requires_tie_break=False,
        complete=True,
    )

    response = service.complete_day_vote(DayVoteStage.FINAL, result)

    assert isinstance(response, DayVoteCompletionResponse)
    assert response.stage == DayVoteStage.FINAL
    assert response.elimination.elimination_ids == ("p2",)
    assert state.players["p2"].alive is False
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.active_stage is None
    assert state.day_vote_state.top_group_ids == ()
    assert state.day_vote_state.final_candidate_ids == ()
    assert state.day_vote_state.tie_break_candidate_ids == ()
    assert state.day_vote_state.lawyer_protected_id is None
    assert state.day_vote_state.pollster_selected_ids is None
    assert state.day_vote_state.survivor_id is None
    # Survivor replacement is once per game, so the consumed flag survives day cleanup.
    assert state.day_vote_state.survivor_replacement_used is True


def test_complete_day_vote_processes_tie_break_eliminations_and_clears_state(monkeypatch):
    stub_elimination_persistence(monkeypatch)
    state = make_state()
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = ("p1", "p2")
    state.day_vote_state.active_stage = None
    service = make_service(state)

    result = TieBreakResult(
        stage=DayVoteStage.TIE_BREAK,
        candidate_ids=("p1", "p2"),
        vote_counts={"p1": 2, "p2": 2},
        tied_ids=("p1", "p2"),
        elimination_ids=("p1", "p2"),
        complete=True,
    )

    response = service.complete_day_vote(DayVoteStage.TIE_BREAK, result)

    assert response.elimination.elimination_ids == ("p1", "p2")
    assert state.players["p1"].alive is False
    assert state.players["p2"].alive is False
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.tie_break_candidate_ids == ()


def test_complete_day_vote_rejects_active_stage():
    state = make_state()
    prepare_final_candidates(state)
    state.day_vote_state.active_stage = DayVoteStage.FINAL.value
    service = make_service(state)

    result = FinalVoteResult(
        stage=DayVoteStage.FINAL,
        candidate_ids=("p1", "p2"),
        vote_counts={"p1": 2, "p2": 1},
        tied_ids=(),
        elimination_ids=("p1",),
        requires_tie_break=False,
        complete=True,
    )

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="while a voting stage is active",
    ):
        service.complete_day_vote(DayVoteStage.FINAL, result)


def test_complete_day_vote_rejects_final_result_requiring_tie_break():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    result = FinalVoteResult(
        stage=DayVoteStage.FINAL,
        candidate_ids=("p1", "p2"),
        vote_counts={"p1": 1, "p2": 1},
        tied_ids=("p1", "p2"),
        elimination_ids=(),
        requires_tie_break=True,
        complete=True,
    )

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="Tie-Break is required",
    ):
        service.complete_day_vote(DayVoteStage.FINAL, result)


def test_complete_day_vote_rejects_result_candidate_mismatch():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    result = FinalVoteResult(
        stage=DayVoteStage.FINAL,
        candidate_ids=("p1", "p3"),
        vote_counts={"p1": 2, "p3": 1},
        tied_ids=(),
        elimination_ids=("p1",),
        requires_tie_break=False,
        complete=True,
    )

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="do not match the active runtime voting state",
    ):
        service.complete_day_vote(DayVoteStage.FINAL, result)


def test_complete_day_vote_requires_matching_result_stage():
    state = make_state()
    prepare_final_candidates(state)
    service = make_service(state)

    result = TieBreakResult(
        stage=DayVoteStage.TIE_BREAK,
        candidate_ids=("p1", "p2"),
        vote_counts={"p1": 2, "p2": 1},
        tied_ids=(),
        elimination_ids=("p1",),
        complete=True,
    )

    with pytest.raises(
        DayVoteApplicationServiceError,
        match="result stage does not match",
    ):
        service.complete_day_vote(DayVoteStage.FINAL, result)
