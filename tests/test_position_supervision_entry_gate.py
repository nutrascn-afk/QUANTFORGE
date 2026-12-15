from datetime import datetime, timezone, timedelta

from backend.persistence_safety import position_supervision_allows_entries


def clean_cycle(now, positions=2):
    return {
        "ts": now.isoformat(),
        "positions_seen": positions,
        "errors": 0,
        "stale_data": 0,
        "history_gaps": 0,
    }


def test_supervision_gate_allows_entries_when_account_has_no_open_positions():
    allowed, reason = position_supervision_allows_entries(None, 0)
    assert allowed is True
    assert reason == ""


def test_supervision_gate_blocks_entries_until_first_cycle_for_restored_positions():
    allowed, reason = position_supervision_allows_entries(None, 2)
    assert allowed is False
    assert "has not completed" in reason


def test_supervision_gate_allows_entries_after_fresh_complete_cycle():
    now = datetime.now(timezone.utc)
    allowed, reason = position_supervision_allows_entries(clean_cycle(now), 2, now=now)
    assert allowed is True
    assert reason == ""


def test_supervision_gate_blocks_entries_when_history_gap_is_reported():
    now = datetime.now(timezone.utc)
    cycle = clean_cycle(now)
    cycle["history_gaps"] = 1
    allowed, reason = position_supervision_allows_entries(cycle, 2, now=now)
    assert allowed is False
    assert "history gap" in reason


def test_supervision_gate_blocks_entries_when_cycle_is_stale():
    now = datetime.now(timezone.utc)
    cycle = clean_cycle(now - timedelta(seconds=181))
    allowed, reason = position_supervision_allows_entries(cycle, 2, now=now)
    assert allowed is False
    assert "stale" in reason


def test_supervision_gate_blocks_when_cycle_did_not_see_all_open_positions():
    now = datetime.now(timezone.utc)
    allowed, reason = position_supervision_allows_entries(clean_cycle(now, positions=1), 2, now=now)
    assert allowed is False
    assert "Not all open positions" in reason


def test_supervision_gate_blocks_on_supervisor_errors_or_stale_data():
    now = datetime.now(timezone.utc)
    for field in ("errors", "stale_data"):
        cycle = clean_cycle(now)
        cycle[field] = 1
        allowed, _ = position_supervision_allows_entries(cycle, 2, now=now)
        assert allowed is False
