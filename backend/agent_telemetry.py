"""Bounded summaries for per-agent run diagnostics."""


def compact_agent_payload(value, depth=0):
    """Keep agent diagnostics useful without returning unbounded scan/news payloads."""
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
