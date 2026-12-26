from backend.supervision_runtime import log_supervision_loop_error


def test_supervision_loop_error_is_persisted_when_store_is_available():
    events = []

    assert log_supervision_loop_error(
        lambda kind, payload: events.append((kind, payload)),
        RuntimeError("market fetch failed"),
    )
    assert events == [(
        "position_supervision_loop_error",
        {"error": "market fetch failed"},
    )]


def test_supervision_loop_survives_database_locked_while_logging_error():
    attempts = []

    def locked_store(kind, payload):
        attempts.append((kind, payload))
        raise RuntimeError("database is locked")

    assert not log_supervision_loop_error(
        locked_store, RuntimeError("supervision cycle failed")
    )
    assert len(attempts) == 1
