import math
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
        self.last_candle_error = None
        self.last_candle_saved_at = None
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

    @staticmethod
    def _utc_iso(value):
        if hasattr(value, "to_pydatetime"):
            value = value.to_pydatetime()
        if not isinstance(value, datetime):
            value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        return value.isoformat()

    def save_market_candles(self, symbol, market, timeframe, provider, frame,
                            max_rows=2000):
        """Idempotently persist validated same-provider 1m OHLCV history."""
        if not self.enabled:
            return 0
        if timeframe != "1m":
            raise ValueError("Only one-minute candles may be persisted for position supervision.")
        if not symbol or not market or not provider:
            raise ValueError("symbol, market and provider are required for candle persistence.")
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or not 1 <= max_rows <= 50000:
            raise ValueError("max_rows must be between 1 and 50000.")
        if frame is None or frame.empty:
            return 0
        required = ("open", "high", "low", "close", "volume")
        if any(column not in frame.columns for column in required):
            raise ValueError("Candle frame is missing required OHLCV columns.")
        captured_at = datetime.now(timezone.utc).isoformat()
        rows = []
        for stamp, candle in frame.tail(max_rows).iterrows():
            values = {name: float(candle[name]) for name in required}
            if not all(math.isfinite(value) for value in values.values()):
                raise ValueError("Candle contains a non-finite OHLCV value.")
            if (min(values[name] for name in ("open", "high", "low", "close")) <= 0
                    or values["volume"] < 0
                    or values["high"] < max(values["open"], values["close"], values["low"])
                    or values["low"] > min(values["open"], values["close"], values["high"])):
                raise ValueError("Candle contains invalid OHLCV relationships.")
            rows.append({
                "provider": str(provider),
                "market": str(market),
                "symbol": str(symbol),
                "timeframe": timeframe,
                "ts": self._utc_iso(stamp),
                **values,
                "captured_at": captured_at,
            })
        if not rows:
            return 0
        try:
            self._request(
                "POST", "quantforge_candles",
                params={"on_conflict": "provider,market,symbol,timeframe,ts"},
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                json=rows,
            )
            self.last_candle_saved_at = captured_at
            self.last_candle_error = None
            self._refresh_error()
            return len(rows)
        except Exception as exc:
            self.last_candle_error = str(exc)[:300]
            self._refresh_error()
            raise

    def load_market_candles(self, symbol, market, timeframe, provider, since, until,
                            max_rows=50000):
        """Load a bounded, ordered candle range from exactly one data provider."""
        if not self.enabled:
            return []
        if timeframe != "1m":
            raise ValueError("Only one-minute candles may be loaded for position supervision.")
        if not symbol or not market or not provider:
            raise ValueError("symbol, market and provider are required for candle retrieval.")
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or not 1 <= max_rows <= 50000:
            raise ValueError("max_rows must be between 1 and 50000.")
        start_iso = self._utc_iso(since)
        end_iso = self._utc_iso(until)
        if datetime.fromisoformat(end_iso) < datetime.fromisoformat(start_iso):
            raise ValueError("until must not precede since.")
        rows = []
        page_size = min(1000, max_rows)
        try:
            while len(rows) < max_rows:
                offset = len(rows)
                end = min(offset + page_size, max_rows) - 1
                response = self._request(
                    "GET", "quantforge_candles",
                    params={
                        "select": "ts,open,high,low,close,volume",
                        "provider": f"eq.{provider}",
                        "market": f"eq.{market}",
                        "symbol": f"eq.{symbol}",
                        "timeframe": f"eq.{timeframe}",
                        "ts": f"gte.{start_iso}",
                        "and": f"(ts.lte.{end_iso})",
                        "order": "ts.asc",
                    },
                    headers={"Range": f"{offset}-{end}"},
                )
                page = response.json()
                rows.extend(page)
                if len(page) < (end - offset + 1):
                    break
            self.last_candle_error = None
            self._refresh_error()
            return rows
        except Exception as exc:
            self.last_candle_error = str(exc)[:300]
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
        self.last_error = (self.last_state_error or self.last_event_error
                           or self.last_candle_error)

    def status(self):
        return {"enabled": self.enabled, "restored": self.restored,
                "last_saved_at": self.last_saved_at, "last_error": self.last_error,
                "last_state_error": self.last_state_error,
                "last_event_error": self.last_event_error,
                "last_candle_saved_at": self.last_candle_saved_at,
                "last_candle_error": self.last_candle_error}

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
