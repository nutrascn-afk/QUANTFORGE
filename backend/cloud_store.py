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

    def _load_event_rows(self, limit, kind=None):
        rows = []
        page_size = 250
        while len(rows) < limit:
            start = len(rows)
            end = min(start + page_size, limit) - 1
            params = {"select": "id,event_key,ts,kind,payload", "order": "id.desc"}
            if kind:
                params["kind"] = f"eq.{kind}"
            response = self._request(
                "GET", "quantforge_events", params=params,
                headers={"Range": f"{start}-{end}"},
            )
            page = response.json()
            rows.extend(page)
            if len(page) < (end - start + 1):
                break
        return rows

    def load_events(self, limit=1200):
        """Load a bounded startup cache plus older critical records.

        The complete audit trail remains in Supabase. Startup only needs recent
        operational events, the 500-point portfolio chart window, up to 500
        recent closed trades for daily review/pattern memory, and recent AI
        review/quota records.
        This avoids loading thousands of repetitive stale-price and supervision
        events into a 512 MiB Render instance.
        """
        if not self.enabled:
            return []
        try:
            events = self._load_event_rows(max(1, int(limit)))
            for kind, kind_limit in (
                ("trade", 500),
                ("ai_daily_review", 100),
                ("ai_auto_committee_review", 100),
                ("ai_quota_usage", 200),
                ("portfolio_snapshot", 500),
            ):
                events.extend(self._load_event_rows(kind_limit, kind=kind))

            # Merge overlapping windows and retain original Supabase ordering.
            unique = {}
            for event in events:
                key = event.get("event_key") or f"id:{event.get('id')}"
                unique[key] = event
            events = sorted(unique.values(), key=lambda item: int(item.get("id", 0)))
            self.last_event_error = None
            self._refresh_error()
            return events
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

    def archive_paper_account(self, snapshot, archive_id=None):
        """Durably archive the complete PaperBroker snapshot before any reset.

        The archive is stored as an immutable event row in quantforge_events.
        Read-after-write verification is required; a successful HTTP status alone
        is not treated as proof that the snapshot is safely archived.
        """
        if not self.enabled:
            raise RuntimeError("Supabase persistence is required to archive the Paper account.")
        try:
            archive_id = str(uuid.UUID(str(archive_id))) if archive_id else str(uuid.uuid4())
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("archive_id must be a valid UUID.") from exc
        archived_at = datetime.now(timezone.utc).isoformat()
        payload = {
            "archive_id": archive_id,
            "archived_at": archived_at,
            "format": "quantforge-paper-account-v1",
            "broker_snapshot": snapshot,
        }
        self._request(
            "POST", "quantforge_events",
            headers={"Prefer": "return=representation"},
            json={"event_key": archive_id, "ts": archived_at,
                  "kind": "paper_account_archive", "payload": payload},
        )
        response = self._request(
            "GET", "quantforge_events",
            params={"event_key": f"eq.{archive_id}",
                    "kind": "eq.paper_account_archive", "select": "event_key,kind,payload",
                    "limit": "1"},
        )
        rows = response.json()
        if not rows or str(rows[0].get("event_key")) != archive_id:
            raise RuntimeError("Paper account archive could not be verified after writing.")
        stored = rows[0].get("payload") or {}
        if stored.get("archive_id") != archive_id or stored.get("broker_snapshot") != snapshot:
            raise RuntimeError("Paper account archive verification did not match the source snapshot.")
        return {"archive_id": archive_id, "archived_at": archived_at,
                "verified": True, "snapshot_version": snapshot.get("version")}
