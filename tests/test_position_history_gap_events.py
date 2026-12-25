from backend.supervision_events import PositionHistoryGapEventGate


def test_repeated_identical_gap_is_logged_once():
    gate = PositionHistoryGapEventGate()
    args = ("LTC/USD", "2026-12-13T05:06:00+00:00", "2026-12-15T07:46:00+00:00")

    assert gate.should_log(*args) is True
    assert gate.should_log(*args) is False
    assert gate.should_log(*args) is False


def test_changed_gap_and_recovered_history_allow_new_event():
    gate = PositionHistoryGapEventGate()
    first = ("LTC/USD", "2026-12-13T05:06:00+00:00", "2026-12-15T07:46:00+00:00")
    changed = ("LTC/USD", "2026-12-13T05:06:00+00:00", "2026-12-16T00:00:00+00:00")

    assert gate.should_log(*first) is True
    assert gate.should_log(*changed) is True
    gate.clear("LTC/USD")
    assert gate.should_log(*first) is True


def test_gap_gate_is_bounded():
    gate = PositionHistoryGapEventGate(max_entries=2)

    assert gate.should_log("A", "1", "2")
    assert gate.should_log("B", "1", "2")
    assert gate.should_log("C", "1", "2")
    assert len(gate._active) == 2
    assert gate.should_log("A", "1", "2")
