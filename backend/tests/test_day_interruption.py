import pytest

from app.engine.day_interruption import (
    DayInterruptionError,
    DayInterruptionKind,
    DayInterruptionOutcome,
    DayInterruptionRequest,
    DayInterruptionResolver,
)


def make_request(
    request_id: str,
    actor_id: str,
    kind: DayInterruptionKind,
    target_id: str,
    accepted_at: float,
) -> DayInterruptionRequest:
    return DayInterruptionRequest(
        request_id=request_id,
        actor_id=actor_id,
        kind=kind,
        target_id=target_id,
        accepted_at=accepted_at,
    )


def test_no_interruption():
    resolver = DayInterruptionResolver()

    result = resolver.resolve([])

    assert result.outcome == DayInterruptionOutcome.NO_INTERRUPTION
    assert result.winning_request_id is None
    assert result.day_should_end is False
    assert result.normal_vote_should_cancel is False
    assert result.requires_god_decision is False


def test_king_alone_wins():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-1",
        10.0,
    )

    result = resolver.resolve([king])

    assert result.outcome == DayInterruptionOutcome.KING_WINS
    assert result.winning_request_id == "king-1"
    assert result.winning_actor_id == "king-player"
    assert result.winning_target_id == "target-1"
    assert result.cancelled_request_ids == ()
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True
    assert result.requires_god_decision is False


def test_suicide_bomber_alone_wins():
    resolver = DayInterruptionResolver()

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-1",
        10.0,
    )

    result = resolver.resolve([bomber])

    assert result.outcome == DayInterruptionOutcome.SUICIDE_BOMBER_WINS
    assert result.winning_request_id == "sb-1"
    assert result.winning_actor_id == "sb-player"
    assert result.winning_target_id == "target-1"
    assert result.cancelled_request_ids == ()
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True
    assert result.requires_god_decision is False


def test_first_accepted_king_cancels_later_suicide_bomber():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-king",
        10.0,
    )

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-sb",
        11.0,
    )

    result = resolver.resolve([king, bomber])

    assert result.outcome == DayInterruptionOutcome.KING_WINS
    assert result.winning_request_id == "king-1"
    assert result.winning_actor_id == "king-player"
    assert result.winning_target_id == "target-king"
    assert result.cancelled_request_ids == ("sb-1",)
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True


def test_first_accepted_suicide_bomber_cancels_later_king():
    resolver = DayInterruptionResolver()

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-sb",
        10.0,
    )

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-king",
        11.0,
    )

    result = resolver.resolve([bomber, king])

    assert result.outcome == DayInterruptionOutcome.SUICIDE_BOMBER_WINS
    assert result.winning_request_id == "sb-1"
    assert result.winning_actor_id == "sb-player"
    assert result.winning_target_id == "target-sb"
    assert result.cancelled_request_ids == ("king-1",)
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True


def test_simultaneous_king_and_suicide_bomber_require_god_decision():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-king",
        10.0,
    )

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-sb",
        10.0,
    )

    result = resolver.resolve([king, bomber])

    assert result.outcome == DayInterruptionOutcome.GOD_DECISION_REQUIRED
    assert result.winning_request_id is None
    assert result.winning_actor_id is None
    assert result.winning_target_id is None
    assert result.cancelled_request_ids == ()
    assert result.day_should_end is False
    assert result.normal_vote_should_cancel is False
    assert result.requires_god_decision is True

    effect = result.effects[0]

    assert effect["effect_type"] == (
        "DAY_INTERRUPTION_GOD_DECISION_REQUIRED"
    )
    assert set(effect["request_ids"]) == {"king-1", "sb-1"}


def test_god_can_choose_king_after_simultaneous_activation():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-king",
        10.0,
    )

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-sb",
        10.0,
    )

    result = resolver.apply_god_decision(
        [king, bomber],
        winning_request_id="king-1",
    )

    assert result.outcome == DayInterruptionOutcome.KING_WINS
    assert result.winning_request_id == "king-1"
    assert result.winning_actor_id == "king-player"
    assert result.winning_target_id == "target-king"
    assert result.cancelled_request_ids == ("sb-1",)
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True
    assert result.requires_god_decision is False


def test_god_can_choose_suicide_bomber_after_simultaneous_activation():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-king",
        10.0,
    )

    bomber = make_request(
        "sb-1",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-sb",
        10.0,
    )

    result = resolver.apply_god_decision(
        [king, bomber],
        winning_request_id="sb-1",
    )

    assert result.outcome == DayInterruptionOutcome.SUICIDE_BOMBER_WINS
    assert result.winning_request_id == "sb-1"
    assert result.winning_actor_id == "sb-player"
    assert result.winning_target_id == "target-sb"
    assert result.cancelled_request_ids == ("king-1",)
    assert result.day_should_end is True
    assert result.normal_vote_should_cancel is True
    assert result.requires_god_decision is False


def test_duplicate_request_ids_are_rejected():
    resolver = DayInterruptionResolver()

    first = make_request(
        "duplicate",
        "king-player",
        DayInterruptionKind.KING,
        "target-1",
        10.0,
    )

    second = make_request(
        "duplicate",
        "sb-player",
        DayInterruptionKind.SUICIDE_BOMBER,
        "target-2",
        11.0,
    )

    with pytest.raises(DayInterruptionError):
        resolver.resolve([first, second])


def test_missing_request_id_is_rejected():
    resolver = DayInterruptionResolver()

    request = make_request(
        "",
        "king-player",
        DayInterruptionKind.KING,
        "target-1",
        10.0,
    )

    with pytest.raises(DayInterruptionError):
        resolver.resolve([request])


def test_missing_actor_id_is_rejected():
    resolver = DayInterruptionResolver()

    request = make_request(
        "king-1",
        "",
        DayInterruptionKind.KING,
        "target-1",
        10.0,
    )

    with pytest.raises(DayInterruptionError):
        resolver.resolve([request])


def test_missing_target_id_is_rejected():
    resolver = DayInterruptionResolver()

    request = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "",
        10.0,
    )

    with pytest.raises(DayInterruptionError):
        resolver.resolve([request])


def test_god_decision_requires_existing_request():
    resolver = DayInterruptionResolver()

    king = make_request(
        "king-1",
        "king-player",
        DayInterruptionKind.KING,
        "target-1",
        10.0,
    )

    with pytest.raises(DayInterruptionError):
        resolver.apply_god_decision(
            [king],
            winning_request_id="does-not-exist",
        )


def test_god_decision_cannot_choose_from_empty_requests():
    resolver = DayInterruptionResolver()

    with pytest.raises(DayInterruptionError):
        resolver.apply_god_decision(
            [],
            winning_request_id="king-1",
        )