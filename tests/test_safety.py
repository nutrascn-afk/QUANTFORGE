import pytest
from backend.config import Settings

def test_live_mode_is_rejected():
 with pytest.raises(RuntimeError):Settings(paper_mode=False,live_trading_enabled=False).validate()

def test_live_trading_flag_is_rejected():
 with pytest.raises(RuntimeError):Settings(paper_mode=True,live_trading_enabled=True).validate()

def test_autoscan_interval_has_safe_minimum():
    with pytest.raises(ValueError):
        Settings(scan_interval_seconds=30).validate()
