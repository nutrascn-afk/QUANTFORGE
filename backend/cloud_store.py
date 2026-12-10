import uuid
from datetime import datetime, timezone

import httpx


def normalize_project_url(url):
    """Accept either the Supabase project URL or a URL ending in /rest/v1.

    PostgREST paths are appended by this module, so keeping /rest/v1 in the
    configured base URL would produce the invalid /rest/v1/rest/v1/... path.
    Repeated suffixes are removed defensively to repair previously copied URLs.
    """
    normalized = (url or "").strip().rstrip("/")
    suffix = "/rest/v1"
    while normalized.lower().endswith(suffix):
        normalized = normalized[:-len(suffix)].rstrip("/")
    return normalized


class SupabasePersistence:
    """Server-only persistence for paper broker state and event history."""

    def __init__(self, url="", secret_key=""):
        self.url = normalize_project_url(url)
        self.secret_key = secret_key
        self.enabled = bool(self.url and self.secret_key)
        self.last_error = None
        self.last_state_error = None
        self.last_event_error = None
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
        return response

    def load_state(self):
        if not self.enabled:
            return None
        try:
            response = self._request("GET", "quantforge_state",
                                     params={"id": "eq.paper", "select": "state,updated_at", "limit": "1"})
            rows = response.json()
            self.restored = bool(rows)
            self.last_state_error = None
            self._refresh_error()
            if rows:
                self.last_saved_at = rows[0].get("updated_at")
                return rows[0]["state"]
            return None
        except Exception as exc:
            self.last_state_error = str(exc)
            self._refresh_error()
            raise

    def save_state(self, state):
        if not self.enabled:
            return False
        try:
            self._request("POST", "quantforge_state",
                          params={"on_conflict": "id"},
                          headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                          json={"id": "paper", "state": state,
                                "updated_at": datetime.now(timezone.utc).isoformat()})
            self.last_saved_at = datetime.now(timezone.utc).isoformat()
            self.last_state_error = None
            self._refresh_error()
            return True
        except Exception as exc:
            self.last_state_error = str(exc)
            self._refresh_error()
            raise

    def append_event(self, kind, payload, ts, event_key):
        if not self.enabled:
            return
        try:
            self._request("POST", "quantforge_events",
                          headers={"Prefer": "return=minimal"},
                          json={"event_key": event_key, "ts": ts, "kind": kind, "payload": payload})
            self.last_event_error = None
            self._refresh_error()
        except Exception as exc:
            self.last_event_error = str(exc)
            self._refresh_error()
            raise

    def load_events(self, limit=5000):
        if not self.enabled:
            return []
        events = []
        page_size = 1000
        try:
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
            self.last_event_error = None
            self._refresh_error()
            return events[-limit:]
        except Exception as exc:
            self.last_event_error = str(exc)
            self._refresh_error()
            raise

    def _refresh_error(self):
        self.last_error = self.last_state_error or self.last_event_error

    def status(self):
        return {"enabled": self.enabled, "restored": self.restored,
                "last_saved_at": self.last_saved_at, "last_error": self.last_error,
                "last_state_error": self.last_state_error,
                "last_event_error": self.last_event_error}
