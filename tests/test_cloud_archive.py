from types import SimpleNamespace

import pytest

from backend.cloud_store import SupabasePersistence


def test_archive_paper_account_requires_read_after_write_match():
    store = SupabasePersistence("https://example.supabase.co", "service-role-test")
    snapshot = {"version": 1, "cash": 10000.0, "positions": [], "trades": []}
    stored = []

    def request(method, table, **kwargs):
        if method == "POST":
            stored.append(kwargs["json"])
            return SimpleNamespace(json=lambda: [stored[-1]])
        return SimpleNamespace(json=lambda: [stored[0]])

    store._request = request
    result = store.archive_paper_account(snapshot, archive_id="123e4567-e89b-12d3-a456-426614174000")

    assert result["verified"] is True
    assert result["archive_id"] == "123e4567-e89b-12d3-a456-426614174000"
    assert stored[0]["kind"] == "paper_account_archive"
    assert stored[0]["event_key"] == "123e4567-e89b-12d3-a456-426614174000"
    assert stored[0]["payload"]["broker_snapshot"] == snapshot


def test_archive_paper_account_rejects_mismatched_readback():
    store = SupabasePersistence("https://example.supabase.co", "service-role-test")
    snapshot = {"version": 1, "cash": 10000.0}
    calls = 0

    def request(method, table, **kwargs):
        nonlocal calls
        calls += 1
        if method == "POST":
            return SimpleNamespace(json=lambda: [])
        return SimpleNamespace(json=lambda: [{
            "event_key": "123e4567-e89b-12d3-a456-426614174001",
            "payload": {"archive_id": "123e4567-e89b-12d3-a456-426614174001", "broker_snapshot": {"cash": 1}},
        }])

    store._request = request
    with pytest.raises(RuntimeError, match="did not match"):
        store.archive_paper_account(snapshot, archive_id="123e4567-e89b-12d3-a456-426614174001")
    assert calls == 2

def test_archive_paper_account_rejects_non_uuid_archive_id():
    store = SupabasePersistence("https://example.supabase.co", "service-role-test")
    with pytest.raises(ValueError, match="valid UUID"):
        store.archive_paper_account({"version": 1}, archive_id="not-a-uuid")

