import asyncio

import httpx

from backend.main import app


def post_archive_reset():
    async def perform():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/api/paper/archive-reset", params={"acknowledge": "true"})
    return asyncio.run(perform())


def test_archive_failure_never_overwrites_current_paper_account(monkeypatch):
    import backend.main as main
    original_broker = main.broker
    monkeypatch.setattr(main, "broker", original_broker)
    before = original_broker.export_state()

    class FailingCloud:
        enabled = True
        def archive_paper_account(self, snapshot):
            raise RuntimeError("archive write failed")

    monkeypatch.setattr(main, "cloud_store", FailingCloud())
    response = post_archive_reset()

    assert response.status_code == 503
    assert main.broker is original_broker
    assert main.broker.export_state() == before


def test_archive_reset_requires_supabase(monkeypatch):
    import backend.main as main
    original_broker = main.broker
    before = original_broker.export_state()
    monkeypatch.setattr(main.cloud_store, "enabled", False)

    response = post_archive_reset()

    assert response.status_code == 503
    assert main.broker is original_broker
    assert main.broker.export_state() == before


def test_archive_reset_verifies_archive_before_persisting_new_account(monkeypatch):
    import backend.main as main
    original_broker = main.broker
    monkeypatch.setattr(main, "broker", original_broker)
    calls = []

    class FakeCloud:
        enabled = True
        def archive_paper_account(self, snapshot):
            calls.append(("archive", snapshot))
            return {"archive_id": "archive-test", "archived_at": "2026-01-01T00:00:00Z",
                    "verified": True, "snapshot_version": snapshot.get("version")}
        def load_state(self):
            calls.append(("verify_new_state", main.broker.export_state()))
            return main.broker.export_state()

    monkeypatch.setattr(main, "cloud_store", FakeCloud())
    monkeypatch.setattr(main, "persist_broker_state", lambda: calls.append(("save_new_state", None)) or True)
    monkeypatch.setattr(main.store, "log", lambda *args, **kwargs: None)
    response = post_archive_reset()

    assert response.status_code == 200
    assert response.json()["archive"]["verified"] is True
    assert [item[0] for item in calls] == ["archive", "save_new_state", "verify_new_state"]
    assert main.broker is not original_broker
    assert main.broker.state()["open_positions"] == []


def test_archive_reset_rolls_back_if_new_state_cannot_be_saved(monkeypatch):
    import backend.main as main
    original_broker = main.broker
    before = original_broker.export_state()

    class FakeCloud:
        enabled = True
        def archive_paper_account(self, snapshot):
            return {"archive_id": "archive-test", "verified": True}
        def load_state(self):
            return main.broker.export_state()

    monkeypatch.setattr(main, "cloud_store", FakeCloud())
    persist_calls = []
    def persist_once_fails_then_rolls_back():
        persist_calls.append(True)
        return len(persist_calls) >= 2
    monkeypatch.setattr(main, "persist_broker_state", persist_once_fails_then_rolls_back)
    response = post_archive_reset()

    assert response.status_code == 503
    assert len(persist_calls) == 2
    assert main.broker is original_broker
    assert main.broker.export_state() == before

def test_archive_reset_blocks_entries_if_rollback_persistence_also_fails(monkeypatch):
    import backend.main as main
    original_broker = main.broker
    monkeypatch.setattr(main, "broker", original_broker)

    class FakeCloud:
        enabled = True
        def archive_paper_account(self, snapshot):
            return {"archive_id": "archive-test", "verified": True}
        def load_state(self):
            return main.broker.export_state()

    monkeypatch.setattr(main, "cloud_store", FakeCloud())
    monkeypatch.setattr(main, "persist_broker_state", lambda: False)
    response = post_archive_reset()

    assert response.status_code == 503
    assert main.broker is original_broker
    assert main.broker.paused is True
    assert "rollback persistence failed" in main.broker.lock_reason.lower()
