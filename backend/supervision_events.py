"""Bound repeated position-history gap telemetry without changing safety state."""
from collections import OrderedDict


class PositionHistoryGapEventGate:
    """Allow one persistent event per distinct gap until it changes or recovers."""

    def __init__(self, max_entries=256):
        self.max_entries = max(1, int(max_entries))
        self._active = OrderedDict()

    def should_log(self, symbol, last_processed_bar, oldest_available_bar):
        key = (str(last_processed_bar), str(oldest_available_bar))
        if self._active.get(symbol) == key:
            self._active.move_to_end(symbol)
            return False
        self._active[symbol] = key
        self._active.move_to_end(symbol)
        while len(self._active) > self.max_entries:
            self._active.popitem(last=False)
        return True

    def clear(self, symbol):
        self._active.pop(symbol, None)
