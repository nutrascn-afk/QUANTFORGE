from backend.cloud_store import SupabasePersistence


class FakeResponse:
    def __init__(self, rows):
        self.rows = rows

    def raise_for_status(self):
        return None

    def json(self):
        return self.rows


class FakeClient:
    def __init__(self):
        self.calls = []
        self.data = {
            None: [
                {"id": 10, "event_key": "e10", "ts": "2026-12-13T00:00:00+00:00", "kind": "scan", "payload": {}},
                {"id": 9, "event_key": "e9", "ts": "2026-12-12T23:59:00+00:00", "kind": "position_supervision_cycle", "payload": {}},
            ],
            "eq.trade": [
                {"id": 3, "event_key": "trade-3", "ts": "2026-12-10T00:00:00+00:00", "kind": "trade", "payload": {"pnl": 2}},
                {"id": 2, "event_key": "trade-2", "ts": "2026-12-09T00:00:00+00:00", "kind": "trade", "payload": {"pnl": -1}},
            ],
            "eq.ai_daily_review": [
                {"id": 4, "event_key": "review-4", "ts": "2026-12-11T23:55:00+00:00", "kind": "ai_daily_review", "payload": {"status": "complete"}},
            ],
            "eq.ai_auto_committee_review": [],
            "eq.ai_quota_usage": [],
            "eq.portfolio_snapshot": [
                {"id": 6, "event_key": "portfolio-6", "ts": "2026-12-12T23:58:00+00:00", "kind": "portfolio_snapshot", "payload": {"equity": 10010}},
                {"id": 5, "event_key": "portfolio-5", "ts": "2026-12-12T23:57:00+00:00", "kind": "portfolio_snapshot", "payload": {"equity": 10005}},
            ],
        }

    def request(self, method, url, headers=None, params=None, **kwargs):
        self.calls.append({"method": method, "params": params, "headers": headers})
        key = (params or {}).get("kind")
        rows = self.data.get(key, [])
        start, end = map(int, headers["Range"].split("-"))
        return FakeResponse(rows[start:end + 1])


def test_load_events_bounds_recent_cache_and_preserves_critical_records():
    cloud = SupabasePersistence("https://example.supabase.co", "service-role-test")
    fake = FakeClient()
    cloud.client = fake

    events = cloud.load_events(limit=2)

    kinds = [event["kind"] for event in events]
    trade_ids = {event["event_key"] for event in events if event["kind"] == "trade"}
    assert trade_ids == {"trade-2", "trade-3"}
    assert "ai_daily_review" in kinds
    assert kinds.count("portfolio_snapshot") == 2
    assert "scan" in kinds
    assert events == sorted(events, key=lambda event: event["id"])
    assert len(fake.calls) == 6
    assert cloud.last_error is None
