import logging

from app.api.games import _log_api_exception


def test_api_exception_logging_includes_structured_diagnostics(caplog):
    caplog.set_level(logging.ERROR)

    try:
        raise RuntimeError("diagnostic failure")
    except RuntimeError as exc:
        _log_api_exception(
            "test_operation",
            exc,
            game_id="game-1",
            room_code="ABC123",
            round_number=2,
            phase="NIGHT",
        )

    record = next(
        record
        for record in caplog.records
        if record.getMessage() == "test_operation failed"
    )
    assert record.diagnostic_context == {
        "operation": "test_operation",
        "exception_type": "RuntimeError",
        "game_id": "game-1",
        "room_code": "ABC123",
        "round_number": 2,
        "phase": "NIGHT",
    }
    assert record.exc_info is not None
