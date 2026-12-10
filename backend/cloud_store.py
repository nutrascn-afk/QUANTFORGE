import uuid
from datetime import datetime, timezone

import httpx


class SupabasePersistence:
    """Server-only persistence for paper broker state and event history."""

    def __init__(self, url="", secret_key=""):
        self.url = url.rstrip("/")
        self.secret_key = secret_key
        self.enabled = bool(self.url and self.secret_key)
        self.last_error = None
        self.last_saved_at = None
        self.restored = False
        self.client = httpx.Client(timeout=8.0) if self.enabled else None

    def _request(self, method, table, **kwargs):
        if not self.enabled:
            return None
        response = self.client.request(
            method,
            f"{self.url}/rest/v1/{table}",
            headers={
                "apikey": self.secret_key,
                "Authorization": f"Bearer {self.secret_key}",
                "Content-Type": "application/json",
                **kwargs.pop("headers", {}),
            },
            **kwargs,
        )
        response.raise_for_status()
        self.last_error = None
        return response

    def load_state(self):
        if not self.enabled:
            return None
        response = self._request("GET", "quantforge_state",
                                 params={"id": "eq.paper", "select": "state,updated_at", "limit": "1"})
        rows = response.json()
        self.restored = bool(rows)
        if rows:
            self.last_saved_at = rows[0].get("updated_at")
            return rows[0]["state"]
        return None

    def save_state(self, state):
        if not self.enabled:
            return False
        self._request("POST", "quantforge_state",
                      params={"on_conflict": "id"},
                      headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                      json={"id": "paper", "state": state,
                            "updated_at": datetime.now(timezone.utc).isoformat()})
        self.last_saved_at = datetime.now(timezone.utc).isoformat()
        return True

    def append_event(self, kind, payload, ts, event_key):
        if not self.enabled:
            return
        self._request("POST", "quantforge_events",
                      headers={"Prefer": "return=minimal"},
                      json={"event_key": event_key, "ts": ts, "kind": kind, "payload": payload})

    def load_events(self, limit=5000):
        if not self.enabled:
            return []
        events = []
        page_size = 1000
        while len(events) < limit:
            start = len(events)
            end = min(start + page_size, limit) - 1
            response = self._request("GET", "quantforge_events",
                                     params={"select": "id,event_key,ts,kind,payload",
                                             "order": "id.desc"},
                                     headers={"Range": f"{start}-{end}"})
            page = response.json()
            events.extend(page)
            if len(page) < (end - start + 1):
                break
        # Restore the newest bounded history, but replay it chronologically.
        events.sort(key=lambda item: int(item.get("id", 0)))
        return events[-limit:]

    def status(self):
        return {"enabled": self.enabled, "restored": self.restored,
                "last_saved_at": self.last_saved_at, "last_error": self.last_error}
