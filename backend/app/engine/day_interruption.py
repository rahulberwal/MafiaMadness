from dataclasses import dataclass
from enum import Enum
from typing import Any


class DayInterruptionError(Exception):
    """Raised when a daytime interruption cannot be resolved safely."""


class DayInterruptionKind(str, Enum):
    KING = "KING"
    SUICIDE_BOMBER = "SUICIDE_BOMBER"


class DayInterruptionOutcome(str, Enum):
    KING_WINS = "KING_WINS"
    SUICIDE_BOMBER_WINS = "SUICIDE_BOMBER_WINS"
    GOD_DECISION_REQUIRED = "GOD_DECISION_REQUIRED"
    NO_INTERRUPTION = "NO_INTERRUPTION"


@dataclass(frozen=True)
class DayInterruptionRequest:
    """
    One accepted daytime interruption request.

    The request represents an activation accepted by the action layer.
    It does not itself resolve the resulting death.
    """

    request_id: str
    actor_id: str
    kind: DayInterruptionKind
    target_id: str
    accepted_at: float


@dataclass(frozen=True)
class DayInterruptionResolution:
    """
    Result of resolving competing daytime interruptions.

    The resolver only decides which interruption, if any, owns the
    remainder of the current day. Actual death resolution remains the
    responsibility of the death/event systems.
    """

    outcome: DayInterruptionOutcome
    winning_request_id: str | None = None
    winning_actor_id: str | None = None
    winning_target_id: str | None = None
    cancelled_request_ids: tuple[str, ...] = ()
    day_should_end: bool = False
    normal_vote_should_cancel: bool = False
    requires_god_decision: bool = False
    effects: tuple[dict[str, Any], ...] = ()


def _validate_request(request: DayInterruptionRequest) -> None:
    """Validate the basic structure of an interruption request."""

    if not request.request_id:
        raise DayInterruptionError(
            "Day interruption request must contain a request ID."
        )

    if not request.actor_id:
        raise DayInterruptionError(
            "Day interruption request must contain an actor ID."
        )

    if not request.target_id:
        raise DayInterruptionError(
            "Day interruption request must contain a target ID."
        )

    if not isinstance(request.kind, DayInterruptionKind):
        raise DayInterruptionError(
            "Day interruption request contains an invalid interruption kind."
        )


def _request_order_key(
    request: DayInterruptionRequest,
) -> tuple[float, str]:
    """
    Provide deterministic ordering for non-simultaneous requests.

    accepted_at is the authoritative ordering value. request_id is used
    only as a deterministic tie-breaker when timestamps are identical.
    """

    return (request.accepted_at, request.request_id)


def resolve_day_interruptions(
    requests: list[DayInterruptionRequest] | tuple[DayInterruptionRequest, ...],
) -> DayInterruptionResolution:
    """
    Resolve accepted King/Suicide Bomber interruptions for one day.

    Rules:
    - No accepted interruption means the day continues normally.
    - The first accepted interruption wins.
    - If multiple different interruptions have exactly the same
      accepted_at timestamp, God must decide.
    - Once one interruption wins, all other accepted interruptions
      are cancelled because the day ends.
    - The normal daytime vote is cancelled when an interruption wins.
    - This function does not resolve deaths or transformations.
    """

    normalized_requests = tuple(requests)

    for request in normalized_requests:
        _validate_request(request)

    if not normalized_requests:
        return DayInterruptionResolution(
            outcome=DayInterruptionOutcome.NO_INTERRUPTION,
            day_should_end=False,
            normal_vote_should_cancel=False,
            requires_god_decision=False,
        )

    request_ids = [request.request_id for request in normalized_requests]

    if len(request_ids) != len(set(request_ids)):
        raise DayInterruptionError(
            "Duplicate daytime interruption request IDs are not allowed."
        )

    ordered_requests = tuple(
        sorted(
            normalized_requests,
            key=_request_order_key,
        )
    )

    earliest_timestamp = ordered_requests[0].accepted_at

    simultaneous_requests = tuple(
        request
        for request in ordered_requests
        if request.accepted_at == earliest_timestamp
    )

    distinct_kinds = {
        request.kind
        for request in simultaneous_requests
    }

    if len(distinct_kinds) > 1:
        return DayInterruptionResolution(
            outcome=DayInterruptionOutcome.GOD_DECISION_REQUIRED,
            cancelled_request_ids=(),
            day_should_end=False,
            normal_vote_should_cancel=False,
            requires_god_decision=True,
            effects=(
                {
                    "effect_type": "DAY_INTERRUPTION_GOD_DECISION_REQUIRED",
                    "request_ids": tuple(
                        request.request_id
                        for request in simultaneous_requests
                    ),
                },
            ),
        )

    winning_request = ordered_requests[0]

    cancelled_request_ids = tuple(
        request.request_id
        for request in normalized_requests
        if request.request_id != winning_request.request_id
    )

    if winning_request.kind == DayInterruptionKind.KING:
        outcome = DayInterruptionOutcome.KING_WINS
        effect_type = "KING_DAY_INTERRUPTION_ACCEPTED"
    elif winning_request.kind == DayInterruptionKind.SUICIDE_BOMBER:
        outcome = DayInterruptionOutcome.SUICIDE_BOMBER_WINS
        effect_type = "SUICIDE_BOMBER_DAY_INTERRUPTION_ACCEPTED"
    else:
        raise DayInterruptionError(
            f"Unsupported daytime interruption kind: "
            f"'{winning_request.kind}'."
        )

    effects = [
        {
            "effect_type": effect_type,
            "request_id": winning_request.request_id,
            "actor_id": winning_request.actor_id,
            "target_id": winning_request.target_id,
        },
        {
            "effect_type": "DAY_VOTE_CANCELLED",
            "reason": "DAY_INTERRUPTION",
        },
        {
            "effect_type": "DAY_ENDED",
            "reason": winning_request.kind.value,
        },
    ]

    if cancelled_request_ids:
        effects.append(
            {
                "effect_type": "DAY_INTERRUPTION_CANCELLED",
                "request_ids": cancelled_request_ids,
                "reason": "ANOTHER_INTERRUPTION_WON",
            }
        )

    return DayInterruptionResolution(
        outcome=outcome,
        winning_request_id=winning_request.request_id,
        winning_actor_id=winning_request.actor_id,
        winning_target_id=winning_request.target_id,
        cancelled_request_ids=cancelled_request_ids,
        day_should_end=True,
        normal_vote_should_cancel=True,
        requires_god_decision=False,
        effects=tuple(effects),
    )


def apply_god_decision(
    requests: list[DayInterruptionRequest]
    | tuple[DayInterruptionRequest, ...],
    winning_request_id: str,
) -> DayInterruptionResolution:
    """
    Resolve a genuinely simultaneous King/Suicide Bomber activation
    after God selects the winning request.

    God decision is intentionally explicit and is never inferred by
    this function.
    """

    normalized_requests = tuple(requests)

    for request in normalized_requests:
        _validate_request(request)

    if not normalized_requests:
        raise DayInterruptionError(
            "God cannot choose an interruption from an empty request set."
        )

    matching_requests = tuple(
        request
        for request in normalized_requests
        if request.request_id == winning_request_id
    )

    if len(matching_requests) != 1:
        raise DayInterruptionError(
            "God's selected interruption request does not exist exactly once."
        )

    winning_request = matching_requests[0]

    cancelled_request_ids = tuple(
        request.request_id
        for request in normalized_requests
        if request.request_id != winning_request.request_id
    )

    if winning_request.kind == DayInterruptionKind.KING:
        outcome = DayInterruptionOutcome.KING_WINS
        effect_type = "KING_DAY_INTERRUPTION_ACCEPTED"
    elif winning_request.kind == DayInterruptionKind.SUICIDE_BOMBER:
        outcome = DayInterruptionOutcome.SUICIDE_BOMBER_WINS
        effect_type = "SUICIDE_BOMBER_DAY_INTERRUPTION_ACCEPTED"
    else:
        raise DayInterruptionError(
            f"Unsupported daytime interruption kind: "
            f"'{winning_request.kind}'."
        )

    effects = (
        {
            "effect_type": effect_type,
            "request_id": winning_request.request_id,
            "actor_id": winning_request.actor_id,
            "target_id": winning_request.target_id,
            "selection_reason": "GOD_DECISION",
        },
        {
            "effect_type": "DAY_VOTE_CANCELLED",
            "reason": "DAY_INTERRUPTION",
        },
        {
            "effect_type": "DAY_ENDED",
            "reason": winning_request.kind.value,
        },
        {
            "effect_type": "DAY_INTERRUPTION_CANCELLED",
            "request_ids": cancelled_request_ids,
            "reason": "GOD_SELECTED_OTHER_INTERRUPTION",
        },
    )

    return DayInterruptionResolution(
        outcome=outcome,
        winning_request_id=winning_request.request_id,
        winning_actor_id=winning_request.actor_id,
        winning_target_id=winning_request.target_id,
        cancelled_request_ids=cancelled_request_ids,
        day_should_end=True,
        normal_vote_should_cancel=True,
        requires_god_decision=False,
        effects=effects,
    )


class DayInterruptionResolver:
    """Facade for daytime King/Suicide Bomber interruption resolution."""

    def resolve(
        self,
        requests: list[DayInterruptionRequest]
        | tuple[DayInterruptionRequest, ...],
    ) -> DayInterruptionResolution:
        """Resolve accepted daytime interruption requests."""

        return resolve_day_interruptions(requests)

    def apply_god_decision(
        self,
        requests: list[DayInterruptionRequest]
        | tuple[DayInterruptionRequest, ...],
        winning_request_id: str,
    ) -> DayInterruptionResolution:
        """Apply God's explicit decision to simultaneous requests."""

        return apply_god_decision(
            requests=requests,
            winning_request_id=winning_request_id,
        )