from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from backend.position_intelligence import assess_position, resolve_bar_exit
from backend.paper import PaperBroker


def position(side="long", stop=90, best=100):
    return SimpleNamespace(
        symbol="TEST", side=side, entry=100.0, stop=float(stop),
        target=130.0 if side == "long" else 70.0,
        initial_stop=90.0 if side == "long" else 110.0,
        best_price=float(best),
        opened_at=(datetime.now(timezone.utc)-timedelta(minutes=30)).isoformat(),
    )


def test_position_metrics_report_r_multiple_and_remaining_reward_risk():
    result = assess_position(position(), 110.0, atr_value=2.0)
    assert result["r_multiple"] == 1.0
    assert result["management_stage"] == "break_even_armed"
    assert result["proposed_stop"] == 100.0
    assert result["remaining_reward_to_risk"] == 1.0
    assert result["age_minutes"] >= 29


def test_long_position_moves_to_breakeven_at_one_r():
    result = assess_position(position(), 110.0, atr_value=2.0)
    assert result["proposed_stop"] == 100.0


def test_long_position_uses_best_price_at_one_and_half_r_for_atr_trailing():
    result = assess_position(position(best=116.0), 115.0, atr_value=2.0)
    assert result["r_multiple"] == 1.5
    assert result["management_stage"] == "volatility_trailing"
    assert result["proposed_stop"] == 112.0


def test_short_position_trailing_is_mirrored_and_never_loosened():
    short = position(side="short", stop=110, best=84)
    result = assess_position(short, 85.0, atr_value=2.0)
    assert result["r_multiple"] == 1.5
    assert result["proposed_stop"] == 88.0
    already_tight = position(side="short", stop=87, best=84)
    result_tight = assess_position(already_tight, 85.0, atr_value=2.0)
    assert result_tight["proposed_stop"] is None


def test_invalid_or_non_finite_marks_never_propose_a_stop():
    for mark in (0, -1, float("nan"), float("inf"), None):
        result = assess_position(position(), mark, atr_value=2.0)
        assert result["status"] == "invalid_data"
        assert result["proposed_stop"] is None


def test_old_paper_snapshots_restore_with_position_intelligence_defaults():
    broker = PaperBroker(fee_rate=0, spread_bps=0, slippage_bps=0)
    snapshot = broker.export_state()
    snapshot["positions"] = [{
        "symbol": "OLD", "side": "long", "quantity": 1.0, "entry": 100.0,
        "stop": 90.0, "target": 120.0, "margin": 100.0,
        "entry_fee": 0.0, "opened_at": datetime.now(timezone.utc).isoformat(),
        "strategy": "legacy",
    }]
    restored = PaperBroker()
    restored.restore_state(snapshot)
    restored_position = restored.positions["OLD"]
    assert restored_position.initial_stop == 90.0
    assert restored_position.best_price == 100.0
    assert restored_position.initial_stop_estimated is True



def test_legacy_positions_with_already_trailed_stops_restore_safely():
    broker = PaperBroker()
    snapshot = broker.export_state()
    snapshot["positions"] = [
        {
            "symbol": "OLD-LONG", "side": "long", "quantity": 1.0, "entry": 100.0,
            "stop": 105.0, "target": 130.0, "margin": 100.0, "entry_fee": 0.0,
            "opened_at": datetime.now(timezone.utc).isoformat(), "strategy": "legacy",
        },
        {
            "symbol": "OLD-SHORT", "side": "short", "quantity": 1.0, "entry": 100.0,
            "stop": 95.0, "target": 70.0, "margin": 100.0, "entry_fee": 0.0,
            "opened_at": datetime.now(timezone.utc).isoformat(), "strategy": "legacy",
        },
    ]
    restored = PaperBroker()
    restored.restore_state(snapshot)
    assert restored.positions["OLD-LONG"].initial_stop_estimated is True
    assert restored.positions["OLD-SHORT"].initial_stop_estimated is True


def test_legacy_long_and_short_positions_keep_atr_trailing_without_fake_r():
    long = position(best=110)
    long.initial_stop = 105.0
    long.stop = 105.0
    long.initial_stop_estimated = True
    long_result = assess_position(long, 110.0, atr_value=2.0)
    assert long_result["r_multiple"] is None
    assert long_result["risk_reference_quality"] == "estimated_legacy_stop"
    assert long_result["proposed_stop"] == 106.0

    short = position(side="short", stop=95, best=90)
    short.initial_stop = 95.0
    short.initial_stop_estimated = True
    short_result = assess_position(short, 90.0, atr_value=2.0)
    assert short_result["r_multiple"] is None
    assert short_result["proposed_stop"] == 94.0



def test_legacy_breakeven_stop_with_unknown_initial_risk_still_trails_safely():
    legacy = position(best=110)
    legacy.stop = 100.0
    legacy.initial_stop = 100.0
    legacy.initial_stop_estimated = True
    result = assess_position(legacy, 110.0, atr_value=2.0)
    assert result["r_multiple"] is None
    assert result["proposed_stop"] == 106.0



def test_long_stop_is_detected_when_only_intrabar_low_touches_it():
    result = resolve_bar_exit(position(), 100, 110, 89)
    assert result == {"status": "exit", "reason": "stop", "price": 90.0}


def test_long_target_is_detected_when_only_intrabar_high_touches_it():
    result = resolve_bar_exit(position(), 100, 131, 95)
    assert result == {"status": "exit", "reason": "target", "price": 130.0}


def test_gap_through_long_stop_uses_worse_open_price():
    result = resolve_bar_exit(position(), 85, 92, 80)
    assert result == {"status": "exit", "reason": "stop", "price": 85.0}


def test_short_stop_and_target_are_mirrored():
    short = position(side="short", stop=110, best=100)
    stop = resolve_bar_exit(short, 100, 112, 95)
    target = resolve_bar_exit(short, 100, 105, 69)
    assert stop == {"status": "exit", "reason": "stop", "price": 110.0}
    assert target == {"status": "exit", "reason": "target", "price": 70.0}


def test_stop_wins_when_stop_and_target_are_both_touched_in_one_bar():
    long = resolve_bar_exit(position(), 100, 135, 85)
    short = resolve_bar_exit(position(side="short", stop=110, best=100), 100, 115, 65)
    assert long == {"status": "exit", "reason": "stop", "price": 90.0}
    assert short == {"status": "exit", "reason": "stop", "price": 110.0}


def test_invalid_ohlc_never_triggers_an_exit():
    for values in ((100, 95, 105), (0, 110, 90), (100, float("nan"), 90)):
        result = resolve_bar_exit(position(), *values)
        assert result["status"] == "invalid_data"
        assert result["price"] is None
