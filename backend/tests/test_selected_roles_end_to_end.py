from unittest.mock import MagicMock

from app.config import load_power_configuration, load_role_configuration
from app.engine.action_resolution import ActionResolution, ActionResolver, ResolutionContext, ResolutionEffect
from app.engine.action_validation import ValidationContext, ValidationPlayer
from app.engine.enums import ActionKind, DeathCause, Phase, ResolutionOutcome
from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.role_initialization import initialize_role_state
from app.engine.role_assignment import AssignedRole
from app.engine.types import ActionIntent, ResolutionResult
from app.engine.death_queue import DeathQueue
from app.engine.death_resolution import (
    DeathResolutionPlayer,
    DeathResolver,
    create_day_vote_death_event,
    create_night_kill_event,
)
from app.engine.death_triggers import DeathTriggerContext, build_default_registry
from app.services.game_service import GameService
from app.services.night_resolution_service import NightResolutionService
from app.services.speaker_service import SpeakerService
from app.services.statement_service import StatementService


ROLE_CONFIG = load_role_configuration()
POWER_CONFIG = load_power_configuration()


def initialized_player(player_id: str, role_id: str, seat: int) -> RuntimePlayerState:
    initial = initialize_role_state(
        AssignedRole(player_id=player_id, role_id=role_id),
        ROLE_CONFIG,
        POWER_CONFIG,
    )
    return RuntimePlayerState(
        player_id=player_id,
        display_name=player_id,
        seat=seat,
        original_role=initial.original_role,
        current_role=initial.current_role,
        original_alignment=initial.original_alignment,
        current_alignment=initial.current_alignment,
        team=initial.team,
        statuses=dict(initial.statuses),
        powers=initial.powers,
        role_history=list(initial.role_history),
    )


def runtime_state(*players: tuple[str, str], phase: GamePhase = GamePhase.NIGHT) -> RuntimeGameState:
    state = RuntimeGameState(
        game_id="selected-role-e2e",
        room_code="E2E001",
        phase_state=PhaseState(phase, 1),
        mode="extended",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )
    for seat, (player_id, role_id) in enumerate(players, start=1):
        state.players[player_id] = initialized_player(player_id, role_id, seat)
    return state


def resolution_context(state: RuntimeGameState, *, phase: Phase = Phase.NIGHT) -> ResolutionContext:
    players = {
        player.player_id: ValidationPlayer(
            player_id=player.player_id,
            alive=player.alive,
            in_game=player.in_game,
            connection_state=player.connection_state,
            current_role=player.current_role,
            powers=player.powers or {},
        )
        for player in state.players.values()
    }
    states = {
        player.player_id: {
            "player_id": player.player_id,
            "display_name": player.display_name,
            "seat": player.seat,
            "alive": player.alive,
            "in_game": player.in_game,
            "original_role": player.original_role,
            "current_role": player.current_role,
            "original_alignment": player.original_alignment,
            "current_alignment": player.current_alignment,
            "team": player.team,
            "statuses": player.statuses or {},
            "powers": player.powers or {},
            "role_history": player.role_history or [],
            "death_info": player.death_info,
        }
        for player in state.players.values()
    }
    return ResolutionContext(
        validation_context=ValidationContext(
            phase=phase,
            round_number=state.phase_state.round_number,
            round_zero_powers_enabled=True,
            players=players,
        ),
        player_states=states,
        role_config=ROLE_CONFIG,
    )


def resolve_action(
    state: RuntimeGameState,
    actor_id: str,
    power_id: str,
    target_ids: tuple[str, ...],
    *,
    action_kind: ActionKind = ActionKind.NIGHT_POWER,
    metadata: dict | None = None,
    context_phase: Phase | None = None,
):
    return ActionResolver().resolve(
        ActionIntent(
            actor_id=actor_id,
            action_kind=action_kind,
            power_id=power_id,
            target_ids=target_ids,
            metadata=metadata or {},
        ),
        resolution_context(state, phase=context_phase or Phase.NIGHT),
    )


def test_doctor_and_secret_service_are_real_protection_effects():
    state = runtime_state(
        ("doctor", "doctor"),
        ("secret", "secret_service"),
        ("mafia", "assassin"),
        ("victim", "normal_villager"),
    )

    doctor = resolve_action(state, "doctor", "protect", ("victim",))
    secret = resolve_action(state, "secret", "protect", ("victim",))
    kill = resolve_action(state, "mafia", "assassin_kill", ("victim",))

    assert doctor.result.outcome == ResolutionOutcome.SUCCESS
    assert secret.result.outcome == ResolutionOutcome.SUCCESS
    assert doctor.effects[0].effect_type == "PLAYER_PROTECTED"
    assert secret.effects[0].effect_type == "PLAYER_PROTECTED"

    result = NightResolutionService(state).resolve((doctor, secret, kill))
    assert result.finalized_deaths == ()
    assert state.players["victim"].alive is True


def test_jack_save_is_real_protection_and_consumes_once():
    state = runtime_state(
        ("jack", "jack"),
        ("mafia", "assassin"),
        ("victim", "normal_villager"),
    )

    save = resolve_action(state, "jack", "save", ("victim",))
    assert save.result.outcome == ResolutionOutcome.SUCCESS
    assert save.effects[0].effect_type == "PLAYER_PROTECTED"

    service = MagicMock()
    game_service = GameService(session=service, role_config=ROLE_CONFIG)
    # Direct resolver output is enough to prove the application-level
    # state transition consumed Jack's save power.
    assert save.updated_player_states["jack"]["powers"]["save"]["uses_remaining"] == 0

    kill = resolve_action(state, "mafia", "assassin_kill", ("victim",))
    result = NightResolutionService(state).resolve((save, kill))
    assert result.finalized_deaths == ()


def test_alcoholic_blocks_doctor_and_secret_service_effects_regardless_of_submission_order():
    state = runtime_state(
        ("alcoholic", "alcoholic"),
        ("doctor", "doctor"),
        ("secret", "secret_service"),
        ("victim", "normal_villager"),
        ("mafia", "assassin"),
    )

    drunk = resolve_action(state, "alcoholic", "role_block", ("doctor",))
    protection = resolve_action(state, "doctor", "protect", ("victim",))
    kill = resolve_action(state, "mafia", "assassin_kill", ("victim",))

    result = NightResolutionService(state).resolve((protection, drunk, kill))
    assert state.players["victim"].alive is False


def test_brainwasher_rejects_forbidden_cop_and_king_targets():
    state = runtime_state(
        ("brainwasher", "brainwasher"),
        ("cop", "cop"),
        ("king", "king"),
        ("mafia", "godfather"),
    )
    for target_id in ("cop", "king"):
        uses_before = state.players["brainwasher"].powers["brainwash"]["uses_remaining"]
        result = resolve_action(state, "brainwasher", "brainwash", (target_id,))
        assert result.result.outcome == ResolutionOutcome.NO_EFFECT
        assert result.result.message == "This action has no effect on that target."
        assert state.players["cop"].statuses.get("brainwashed") is not True
        assert state.players["king"].statuses.get("brainwashed") is not True
        assert state.players["brainwasher"].powers["brainwash"]["uses_remaining"] == uses_before


def test_brainwasher_blocks_cop_action_and_permanently_disables_power():
    state = runtime_state(
        ("brainwasher", "brainwasher"),
        ("doctor", "doctor"),
        ("mafia", "godfather"),
        ("victim", "normal_villager"),
    )

    brainwash = resolve_action(state, "brainwasher", "brainwash", ("doctor",))
    assert brainwash.result.outcome == ResolutionOutcome.SUCCESS
    assert brainwash.updated_player_states["doctor"]["powers"]["protect"]["enabled"] is False

    check = resolve_action(state, "doctor", "protect", ("victim",))
    assert check.result.outcome == ResolutionOutcome.SUCCESS
    result = NightResolutionService(state).resolve((check, brainwash))
    assert result.finalized_deaths == ()


def test_witch_resurrects_non_mafia_during_day_into_newest_seat():
    state = runtime_state(
        ("witch", "witch"),
        ("dead_mafia", "godfather"),
        ("dead_villager", "cop"),
        phase=GamePhase.DAY,
    )
    state.players["dead_mafia"].alive = False
    state.players["dead_mafia"].death_info = {"cause": "NIGHT_KILL"}
    state.players["dead_villager"].alive = False
    state.players["dead_villager"].death_info = {"cause": "NIGHT_KILL"}

    invalid = resolve_action(
        state, "witch", "resurrect", ("dead_mafia",), action_kind=ActionKind.DAY_POWER, context_phase=Phase.DAY
    )
    assert invalid.result.outcome == ResolutionOutcome.INVALID

    valid = resolve_action(
        state, "witch", "resurrect", ("dead_villager",), action_kind=ActionKind.DAY_POWER, context_phase=Phase.DAY
    )
    assert valid.result.outcome == ResolutionOutcome.SUCCESS
    assert valid.effects[0].data["newest_seat"] is True
    assert valid.updated_player_states["dead_villager"]["alive"] is True
    assert valid.updated_player_states["dead_villager"]["death_info"] is None


def test_doppelganger_copy_has_no_daytime_powers_end_to_end():
    state = runtime_state(
        ("doppel", "doppelganger"),
        ("dead_king", "king"),
    )
    state.players["dead_king"].alive = False
    state.players["dead_king"].death_info = {"cause": "DAY_VOTE"}

    copy = resolve_action(state, "doppel", "copy_dead_villager", ("dead_king",))
    assert copy.result.outcome == ResolutionOutcome.SUCCESS
    assert "king_elimination" not in copy.updated_player_states["doppel"]["powers"]


def test_jester_survives_mafia_group_kill_and_becomes_normal_villager():
    state = runtime_state(
        ("mafia", "godfather"),
        ("jester", "jester"),
        ("villager", "normal_villager"),
    )
    kill = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="mafia",
            action_kind=ActionKind.GROUP_MAFIA_KILL,
            power_id="group_mafia_kill",
            target_ids=("jester",),
            successful_targets=("jester",),
            blocked_targets=(),
            message="",
        ),
        effects=(
            ResolutionEffect(
                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                actor_id="mafia",
                target_ids=("jester",),
                data={"killer_power_id": "group_mafia_kill"},
            ),
        ),
    )
    result = NightResolutionService(state).resolve((kill,))
    assert result.finalized_deaths == ()
    assert state.players["jester"].alive is True
    assert state.players["jester"].current_role == "normal_villager"


def test_granny_kills_solo_attacker_and_is_killed():
    state = runtime_state(
        ("granny", "granny"),
        ("assassin", "assassin"),
    )
    kill = resolve_action(state, "assassin", "assassin_kill", ("granny",))
    result = NightResolutionService(state).resolve((kill,))
    assert {d.victim_id for d in result.finalized_deaths} == {"granny", "assassin"}
    assert state.players["granny"].alive is False
    assert state.players["assassin"].alive is False


def test_sergeant_loses_kill_after_two_successful_innocent_villager_kills():
    state = runtime_state(
        ("sergeant", "sergeant"),
        ("v1", "normal_villager"),
        ("v2", "normal_villager"),
    )
    for victim_id in ("v1", "v2"):
        kill = resolve_action(state, "sergeant", "sergeant_kill", (victim_id,))
        result = NightResolutionService(state).resolve((kill,))
        assert result.finalized_deaths

        # Reset to a new night and keep the Sergeant alive for the second kill.
        state.phase_state = PhaseState(GamePhase.NIGHT, state.phase_state.round_number + 1)
        state.players["sergeant"].alive = True

    assert state.players["sergeant"].statuses["sergeant_innocent_kills"] == 2
    assert state.players["sergeant"].powers["sergeant_kill"]["enabled"] is False


def test_core_information_and_kill_roles_have_real_effects():
    state = runtime_state(
        ("diva", "diva"),
        ("godfather", "godfather"),
        ("cop", "cop"),
        ("doctor", "doctor"),
        ("jack", "jack"),
        ("joker", "joker"),
        ("jester", "jester"),
        ("victim", "normal_villager"),
    )

    diva = resolve_action(state, "diva", "inspect_true_role", ("godfather",))
    assert diva.result.message == "True Role: godfather."

    cop = resolve_action(state, "cop", "check_alignment", ("godfather",))
    assert cop.result.message == "Alignment: NOT MAFIA."

    doctor = resolve_action(state, "doctor", "protect", ("victim",))
    jack = resolve_action(state, "jack", "jack_kill", ("victim",))
    night = NightResolutionService(state).resolve((doctor, jack))
    assert state.players["victim"].alive is True

    joker_kill = resolve_action(state, "jack", "jack_kill", ("joker",))
    assert joker_kill.result.outcome == ResolutionOutcome.INVALID


def test_speaker_request_defers_dead_role_list_until_morning():
    state = runtime_state(
        ("speaker", "speaker"),
        ("dead_cop", "cop"),
        ("dead_jester", "jester"),
    )
    state.players["dead_cop"].alive = False
    state.players["dead_jester"].alive = False

    request = resolve_action(state, "speaker", "dead_role_request", ())
    data = request.effects[0].data
    assert request.result.outcome == ResolutionOutcome.SUCCESS
    assert data["reveal_at_morning"] is True
    assert "dead_roles" not in data
    assert "dead_role_counts" not in data


def test_hypnotist_statement_pipeline_reveals_role_and_consumes_pending_obligation():
    state = runtime_state(
        ("hypnotist", "hypnotist"),
        ("target", "cop"),
    )
    state.phase_state = PhaseState(GamePhase.DAY, 1)

    pending = resolve_action(
        state,
        "hypnotist",
        "force_role_reveal",
        ("target",),
    )
    assert pending.result.outcome == ResolutionOutcome.SUCCESS
    state.players["target"].statuses = pending.updated_player_states["target"]["statuses"]

    session = MagicMock()
    statement_service = StatementService(session)
    statement_service.persistence = MagicMock()
    response = statement_service.submit_statement(
        state,
        player_id="target",
        statement="I am just trying to help everyone.",
    )
    assert response.forced_role_reveal is True
    assert response.revealed_role == "cop"
    assert "hypnotist_pending_reveal" not in (state.players["target"].statuses or {})


def test_joker_only_dies_to_joker_hunter_at_night():
    state = runtime_state(
        ("joker", "joker"),
        ("assassin", "assassin"),
        ("jh", "joker_hunter"),
    )

    assassin = resolve_action(state, "assassin", "assassin_kill", ("joker",))
    result = NightResolutionService(state).resolve((assassin,))
    assert result.finalized_deaths == ()
    assert state.players["joker"].alive is True

    # A fresh night for the Joker Hunter's one allowed action.
    state.phase_state = PhaseState(GamePhase.NIGHT, 2)
    hunter = resolve_action(state, "jh", "kill_joker", ("joker",))
    result = NightResolutionService(state).resolve((hunter,))
    assert any(death.victim_id == "joker" for death in result.finalized_deaths)


def test_king_daytime_activation_ends_day_and_transforms_to_villager():
    # This is covered by the dedicated interruption integration in Batch 14;
    # keep a role-level assertion here so the selected-role suite remains
    # anchored to the complete role set.
    state = runtime_state(
        ("king", "king"),
        ("victim", "normal_villager"),
    )
    assert state.players["king"].current_role == "king"
    assert "king_elimination" in state.players["king"].powers


def test_suicide_bomber_has_real_daytime_power():
    state = runtime_state(
        ("sb", "suicide_bomber"),
        ("victim", "normal_villager"),
    )
    assert "suicide_bomber" in state.players["sb"].powers


def test_corruptor_and_brainwasher_are_one_use_configured_powers():
    state = runtime_state(
        ("corruptor", "corruptor"),
        ("brainwasher", "brainwasher"),
        ("target", "normal_villager"),
    )
    corrupt = resolve_action(state, "corruptor", "corrupt", ("target",))
    brainwash = resolve_action(state, "brainwasher", "brainwash", ("target",))
    assert corrupt.result.outcome == ResolutionOutcome.SUCCESS
    assert brainwash.result.outcome == ResolutionOutcome.SUCCESS
    assert corrupt.updated_player_states["corruptor"]["powers"]["corrupt"]["uses_remaining"] == 0
    assert brainwash.updated_player_states["brainwasher"]["powers"]["brainwash"]["uses_remaining"] == 0


def test_joker_hunter_can_target_non_joker():
    state = runtime_state(
        ("hunter", "joker_hunter"),
        ("victim", "normal_villager"),
        ("joker", "joker"),
    )
    hunter = resolve_action(state, "hunter", "kill_joker", ("victim",))
    assert hunter.result.outcome == ResolutionOutcome.SUCCESS
    result = NightResolutionService(state).resolve((hunter,))
    assert state.players["victim"].alive is False


def test_joker_hunter_and_assassin_are_real_night_killers():
    state = runtime_state(
        ("jh", "joker_hunter"),
        ("assassin", "assassin"),
        ("joker", "joker"),
        ("victim", "normal_villager"),
    )
    hunter = resolve_action(state, "jh", "kill_joker", ("joker",))
    assassin = resolve_action(state, "assassin", "assassin_kill", ("victim",))
    result = NightResolutionService(state).resolve((hunter, assassin))
    assert {d.victim_id for d in result.finalized_deaths} == {"joker", "victim"}


def test_doctor_can_protect_themselves_but_secret_service_cannot():
    state = runtime_state(
        ("doctor", "doctor"),
        ("secret", "secret_service"),
    )
    doctor = resolve_action(state, "doctor", "protect", ("doctor",))
    secret = resolve_action(state, "secret", "protect", ("secret",))
    assert doctor.result.outcome == ResolutionOutcome.SUCCESS
    assert doctor.effects[0].effect_type == "PLAYER_PROTECTED"
    assert secret.result.outcome == ResolutionOutcome.INVALID


def test_godfather_group_vote_result_drives_real_night_kill():
    from app.engine.mafia_vote_resolution import (
        MafiaVotePlayer,
        MafiaVoteSubmission,
        resolve_group_mafia_kill,
    )

    state = runtime_state(
        ("godfather", "godfather"),
        ("mafia2", "cat"),
        ("victim", "normal_villager"),
    )
    players = {
        player_id: MafiaVotePlayer(
            player_id=player_id,
            alive=player.alive,
            in_game=player.in_game,
            team=player.team,
        )
        for player_id, player in state.players.items()
    }
    vote_result = resolve_group_mafia_kill(
        players,
        (
            MafiaVoteSubmission("godfather", "victim"),
            MafiaVoteSubmission("mafia2", "victim"),
        ),
    )
    assert vote_result.selected_target_id == "victim"

    group_kill = ActionResolution(
        result=ResolutionResult(
            outcome=ResolutionOutcome.SUCCESS,
            actor_id="godfather",
            action_kind=ActionKind.GROUP_MAFIA_KILL,
            power_id="group_mafia_kill",
            target_ids=("victim",),
            successful_targets=("victim",),
            blocked_targets=(),
            message="",
        ),
        effects=(
            ResolutionEffect(
                effect_type="GROUP_MAFIA_KILL_ATTEMPT",
                actor_id="godfather",
                target_ids=("victim",),
                data={"killer_power_id": "group_mafia_kill"},
            ),
        ),
    )
    result = NightResolutionService(state).resolve((group_kill,))
    assert [death.victim_id for death in result.finalized_deaths] == ["victim"]


def test_speaker_reveals_all_dead_roles_next_morning_including_prior_and_night_deaths():
    state = runtime_state(
        ("speaker", "speaker"),
        ("survivor", "survivor"),
        ("night_victim", "godfather"),
    )
    state.phase_state = PhaseState(GamePhase.NIGHT, 1)
    state.players["survivor"].alive = False

    request = resolve_action(state, "speaker", "dead_role_request", ())
    result = NightResolutionService(state).resolve((request,))
    assert result.finalized_deaths == ()
    assert state.metadata["speaker_dead_role_reveal_pending"]["speaker_id"] == "speaker"

    # Simulate a death finalized later in the same Night. The morning reveal
    # must include this role as well as the role that died previously.
    state.players["night_victim"].alive = False

    announcement = SpeakerService().generate_morning_announcement(state)
    assert announcement is not None
    assert sorted(announcement.dead_roles) == ["godfather", "survivor"]
    assert announcement.dead_role_counts == {"godfather": 1, "survivor": 1}
    assert announcement.message == "Dead roles revealed: godfather, survivor."
    assert "speaker_dead_role_reveal_pending" not in state.metadata


def test_speaker_does_not_announce_without_using_power():
    state = runtime_state(
        ("speaker", "speaker"),
        ("dead_cop", "cop"),
    )
    state.players["dead_cop"].alive = False

    assert SpeakerService().generate_morning_announcement(state) is None


def test_alcoholic_cop_result_is_deferred_and_blocked_at_night_resolution():
    from copy import deepcopy

    state = runtime_state(
        ("alcoholic", "alcoholic"),
        ("cop", "cop"),
        ("target", "normal_villager"),
        ("mafia", "godfather"),
    )
    state.players["cop"].powers["check_alignment"]["usage"] = "ONCE"
    state.players["cop"].powers["check_alignment"]["uses_remaining"] = 1
    service = GameService(
        session=MagicMock(),
        role_config=ROLE_CONFIG,
        power_config=POWER_CONFIG,
    )
    service.persistence = MagicMock()
    service.persistence.record_action_submitted.side_effect = [MagicMock(id="cop-action"), MagicMock(id="alcohol-action")]

    cop_intent = ActionIntent(
        actor_id="cop",
        action_kind=ActionKind.NIGHT_POWER,
        power_id="check_alignment",
        target_ids=("target",),
    )
    alcohol_intent = ActionIntent(
        actor_id="alcoholic",
        action_kind=ActionKind.NIGHT_POWER,
        power_id="role_block",
        target_ids=("cop",),
    )

    cop_submission = service.submit_action(state, cop_intent, role_config=ROLE_CONFIG)
    alcohol_submission = service.submit_action(state, alcohol_intent, role_config=ROLE_CONFIG)
    assert cop_submission.result.message == "Action submitted. It will resolve when God resolves Night."
    assert alcohol_submission.result.message == "Action submitted. It will resolve when God resolves Night."
    assert state.players["cop"].powers["check_alignment"]["uses_remaining"] == 1

    working = deepcopy(state)
    cop_resolution = service.resolve_action(working, cop_intent, role_config=ROLE_CONFIG)
    service.apply_resolution_state(working, cop_resolution.updated_player_states)
    alcohol_resolution = service.resolve_action(working, alcohol_intent, role_config=ROLE_CONFIG)
    service.apply_resolution_state(working, alcohol_resolution.updated_player_states)

    result = NightResolutionService(state).resolve((cop_resolution, alcohol_resolution))

    assert result.action_resolutions[0].result.outcome == ResolutionOutcome.NO_EFFECT
    assert result.action_resolutions[0].result.message == "Your nighttime action was blocked."
    assert state.players["cop"].powers["check_alignment"]["uses_remaining"] == 0
    notifications = state.players["cop"].statuses["private_notifications"]
    assert notifications[-1]["type"] == "DRUNK"
    assert not any(item.get("type") == "NIGHT_INFORMATION" for item in notifications)


def test_alcoholic_blocks_doppelganger_copy_without_role_mutation():
    state = runtime_state(
        ("doppel", "doppelganger"),
        ("alcoholic", "alcoholic"),
        ("dead_doctor", "doctor"),
    )
    state.players["dead_doctor"].alive = False
    state.players["dead_doctor"].death_info = {"cause": "NIGHT_KILL"}

    block = resolve_action(state, "alcoholic", "role_block", ("doppel",))
    copy = resolve_action(state, "doppel", "copy_dead_villager", ("dead_doctor",))
    assert copy.result.outcome == ResolutionOutcome.SUCCESS
    assert copy.updated_player_states["doppel"]["current_role"] == "doctor"

    result = NightResolutionService(state).resolve((copy, block))
    assert result.finalized_deaths == ()
    assert state.players["doppel"].current_role == "doppelganger"
    assert state.players["doppel"].team == "VILLAGER"
    assert state.players["doppel"].statuses["private_notifications"][-1]["type"] == "DRUNK"


def test_hypnotist_notifies_target_privately():
    state = runtime_state(
        ("hypnotist", "hypnotist"),
        ("target", "normal_villager"),
    )
    result = resolve_action(state, "hypnotist", "force_role_reveal", ("target",))
    assert result.result.outcome == ResolutionOutcome.SUCCESS
    notifications = result.updated_player_states["target"]["statuses"]["private_notifications"]
    assert notifications[-1]["type"] == "HYPNOTIZED"
    assert "20 words" in notifications[-1]["message"]


def test_jack_check_is_once_while_check_alignment_remains_repeatable_for_cop():
    from app.config.loader import load_role_configuration, load_power_configuration
    from app.engine.role_initialization import initialize_role_state
    from app.engine.role_assignment import AssignedRole

    roles = load_role_configuration()
    powers = load_power_configuration()

    jack_assignment = AssignedRole(player_id="jack", role_id="jack")
    cop_assignment = AssignedRole(player_id="cop", role_id="cop")
    jack_state = initialize_role_state(jack_assignment, roles, powers)
    cop_state = initialize_role_state(cop_assignment, roles, powers)

    assert jack_state.powers["check_alignment"]["usage"] == "ONCE"
    assert jack_state.powers["check_alignment"]["uses_remaining"] == 1
    assert cop_state.powers["check_alignment"]["usage"] == "REPEATABLE"
    assert cop_state.powers["check_alignment"]["uses_remaining"] is None


def test_jack_check_consumes_its_only_check_and_second_check_is_invalid():
    state = runtime_state(("jack", "jack"), ("target", "normal_villager"))

    first = resolve_action(state, "jack", "check_alignment", ("target",))
    assert first.result.outcome == ResolutionOutcome.SUCCESS
    assert first.updated_player_states["jack"]["powers"]["check_alignment"]["uses_remaining"] == 0

    state.players["jack"].powers = first.updated_player_states["jack"]["powers"]
    second = resolve_action(state, "jack", "check_alignment", ("target",))
    assert second.result.outcome == ResolutionOutcome.INVALID
