"""Bounded, thread-safe-friendly telemetry primitives for QUANTFORGE agents."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


HEALTHY_STATUSES = {"complete", "normal"}
IDLE_STATUSES = {
    "idle", "insufficient_data", "insufficient_sample",
    "insufficient_calibration_sample", "configured_on_demand",
    "not_configured", "unavailable", "pending",
}
# These statuses contain a usable but explicitly limited result. They must not
# appear green/healthy in the dashboard: the limitation is operationally relevant.
DEGRADED_STATUSES = {
    "historical_conditional_statistics", "proxy_only", "estimated",
    "indicative_only", "small_sample", "throttled", "partial",
    "invalid_data", "stale_data", "blocked",
}


def compact_agent_payload(value: Any, depth: int = 0) -> Any:
    """Keep diagnostics useful while bounding nested payload size."""
    if depth >= 4:
        return str(value)[:320]
    if isinstance(value, dict):
        return {
            str(key)[:80]: compact_agent_payload(item, depth + 1)
            for key, item in list(value.items())[:16]
        }
    if isinstance(value, (list, tuple)):
        return [compact_agent_payload(item, depth + 1) for item in value[:5]]
    if isinstance(value, str):
        return value[:320]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:320]


def agent_health_status(status: str | None) -> str:
    """Translate a run result into dashboard health without hiding failures."""
    normalized = str(status or "unknown").strip().lower()
    if normalized in IDLE_STATUSES:
        return "idle"
    if normalized in HEALTHY_STATUSES:
        return "active"
    if normalized in DEGRADED_STATUSES:
        return "degraded"
    return "degraded"


def build_agent_record(
    status: str,
    detail: str = "",
    input_data: dict | None = None,
    output: Any = None,
    error: str | None = None,
    run_ts: str | None = None,
    duration_ms: int | float | None = None,
) -> dict:
    """Build a bounded last-run record; callers own synchronization."""
    record = {
        "status": str(status or "unknown")[:48],
        "health": agent_health_status(status),
        "detail": str(detail or "")[:320],
        "ts": run_ts or datetime.now(timezone.utc).isoformat(),
        "input": compact_agent_payload(input_data or {}),
        "output": compact_agent_payload(output if output is not None else detail),
        "error": str(error)[:320] if error else None,
    }
    if duration_ms is not None:
        try:
            record["duration_ms"] = max(0, round(float(duration_ms)))
        except (TypeError, ValueError):
            pass
    return record
