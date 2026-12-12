"""Central quota telemetry and optional daily budget guard for external AI providers.

Provider-side limits remain authoritative. A zero configured cap means observe-only:
do not invent a provider quota when the account/model tier is unknown.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import datetime, timezone, timedelta
from typing import Any


class AIQuotaExceeded(RuntimeError):
    pass


def _duration_seconds(value: Any) -> float | None:
    if value is None:
        return None
    raw = str(value).strip().lower()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", raw)
    if not parts:
        return None
    scale = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    return sum(float(amount) * scale[unit] for amount, unit in parts)


class AIQuotaManager:
    PROVIDERS = ("gemini", "groq", "openrouter")

    def __init__(self, store):
        self.store = store
        self._lock = threading.RLock()
        self._reserved: dict[tuple[str, str], int] = {}
        self._reserved_tokens: dict[tuple[str, str], int] = {}
        self._cooldown_until: dict[str, datetime] = {}

    @staticmethod
    def _reserve_fraction() -> float:
        try:
            return min(0.50, max(0.0, float(os.getenv("AI_QUOTA_RESERVE_FRACTION", "0.15"))))
        except (TypeError, ValueError):
            return 0.15

    @staticmethod
    def _cap(provider: str, suffix: str) -> int:
        name = f"AI_{provider.upper()}_DAILY_{suffix}"
        try:
            return max(0, int(os.getenv(name, "0")))
        except (TypeError, ValueError):
            return 0

    def _usage(self, provider: str) -> dict[str, int]:
        today = datetime.now(timezone.utc).date().isoformat()
        return self.store.ai_quota_usage_today(provider, today)

    def reserve(self, provider: str, model: str, max_tokens: int = 0, bypass_cooldown: bool = False) -> None:
        provider = provider.lower()
        if provider not in self.PROVIDERS:
            raise ValueError("Unknown AI provider.")
        now = datetime.now(timezone.utc)
        with self._lock:
            cooldown = self._cooldown_until.get(provider)
            if cooldown and cooldown > now and not bypass_cooldown:
                raise AIQuotaExceeded(f"{provider} temporarily paused after provider rate-limit response.")
            usage = self._usage(provider)
            reported = usage.get("provider_reported_limits") or {}
            reported_at = usage.get("provider_reported_at")
            reported_age = None
            if reported_at:
                try:
                    reported_time = datetime.fromisoformat(str(reported_at).replace("Z", "+00:00"))
                    if reported_time.tzinfo is None:
                        reported_time = reported_time.replace(tzinfo=timezone.utc)
                    reported_age = max(0.0, (now - reported_time).total_seconds())
                except (TypeError, ValueError):
                    reported_age = None
            reported_requests = reported.get("requests_remaining")
            reported_tokens = reported.get("tokens_remaining")
            try:
                requests_left = int(reported_requests) if reported_requests is not None else None
            except (TypeError, ValueError):
                requests_left = None
            try:
                tokens_left = int(reported_tokens) if reported_tokens is not None else None
            except (TypeError, ValueError):
                tokens_left = None
            if reported_age is not None and usage.get("provider_last_status") == "rate_limited":
                retry_after = _duration_seconds(reported.get("retry_after_seconds")) or 60.0
                if reported_age < retry_after:
                    raise AIQuotaExceeded(f"{provider} is in a persisted provider cooldown; retry in about {max(1, int(retry_after-reported_age))}s.")
            reserve_fraction = self._reserve_fraction()
            try:
                request_limit = int(reported.get("requests_limit")) if reported.get("requests_limit") is not None else None
            except (TypeError, ValueError):
                request_limit = None
            try:
                token_limit = int(reported.get("tokens_limit")) if reported.get("tokens_limit") is not None else None
            except (TypeError, ValueError):
                token_limit = None
            request_buffer = max(1, int(request_limit * reserve_fraction)) if request_limit else 0
            token_buffer = max(1, int(token_limit * reserve_fraction)) if token_limit else 0
            if reported_age is not None and requests_left is not None:
                reset = _duration_seconds(reported.get("requests_reset")) or 60.0
                if requests_left <= request_buffer and reported_age < reset:
                    raise AIQuotaExceeded(f"{provider} provider request window reached its {reserve_fraction:.0%} safety reserve; reset in about {max(1, int(reset-reported_age))}s.")
            if reported_age is not None and tokens_left is not None:
                reset = _duration_seconds(reported.get("tokens_reset")) or 10.0
                required = max(0, int(max_tokens)) + token_buffer
                if tokens_left < required and reported_age < reset:
                    raise AIQuotaExceeded(f"{provider} provider token window reached its {reserve_fraction:.0%} safety reserve; reset in about {max(1, int(reset-reported_age))}s.")
            key = (provider, now.date().isoformat())
            pending = self._reserved.get(key, 0)
            request_cap = self._cap(provider, "REQUESTS")
            token_cap = self._cap(provider, "TOKENS")
            pending_tokens = self._reserved_tokens.get(key, 0)
            if request_cap and usage["requests"] + pending + 1 > request_cap:
                raise AIQuotaExceeded(f"{provider} configured daily request budget exhausted.")
            if token_cap and usage["tokens"] + pending_tokens + max(0, int(max_tokens)) > token_cap:
                raise AIQuotaExceeded(f"{provider} configured daily token budget exhausted.")
            self._reserved[key] = pending + 1
            self._reserved_tokens[key] = pending_tokens + max(0, int(max_tokens))

    def record(self, provider: str, model: str, status: str,
               usage: dict[str, Any] | None = None,
               rate_limits: dict[str, Any] | None = None,
               error: str | None = None,
               max_tokens: int = 0) -> None:
        provider = provider.lower()
        now = datetime.now(timezone.utc)
        key = (provider, now.date().isoformat())
        with self._lock:
            self._reserved[key] = max(0, self._reserved.get(key, 0) - 1)
            self._reserved_tokens[key] = max(0, self._reserved_tokens.get(key, 0) - max(0, int(max_tokens)))
            retry_after = (rate_limits or {}).get("retry_after_seconds")
            if status == "rate_limited":
                try:
                    seconds = min(3600, max(1, int(float(retry_after or 60))))
                except (TypeError, ValueError):
                    seconds = 60
                self._cooldown_until[provider] = now + timedelta(seconds=seconds)
            elif status == "success":
                self._cooldown_until.pop(provider, None)
        safe_usage = usage if isinstance(usage, dict) else {}
        safe_limits = rate_limits if isinstance(rate_limits, dict) else {}
        self.store.log("ai_quota_usage", {
            "provider": provider, "model": model, "status": status,
            "usage": {
                "prompt_tokens": safe_usage.get("prompt_tokens"),
                "completion_tokens": safe_usage.get("completion_tokens"),
                "total_tokens": safe_usage.get("total_tokens"),
            },
            "rate_limits": safe_limits,
            "max_tokens_reserved": max(0, int(max_tokens)),
            "error": error,
        })

    def status(self) -> dict[str, Any]:
        result = {}
        for provider in self.PROVIDERS:
            usage = self._usage(provider)
            request_cap = self._cap(provider, "REQUESTS")
            token_cap = self._cap(provider, "TOKENS")
            cooldown = self._cooldown_until.get(provider)
            result[provider] = {
                "requests_today": usage["requests"],
                "tokens_today": usage["tokens"],
                "provider_reported_limits": usage.get("provider_reported_limits") or {},
                "provider_reported_at": usage.get("provider_reported_at"),
                "provider_last_status": usage.get("provider_last_status"),
                "configured_daily_request_cap": request_cap or None,
                "configured_daily_token_cap": token_cap or None,
                "request_budget_remaining": max(0, request_cap - usage["requests"]) if request_cap else None,
                "token_budget_remaining": max(0, token_cap - usage["tokens"]) if token_cap else None,
                "mode": "guarded" if request_cap or token_cap else "provider_native_limits",
                "cooldown_until": cooldown.isoformat() if cooldown and cooldown > datetime.now(timezone.utc) else None,
            }
        return {
            "timezone": "UTC",
            "providers": result,
            "policy": "Provider limits are authoritative. Zero internal caps means observe-only; no account quota is guessed.",
            "reserve_fraction": self._reserve_fraction(),
        }
