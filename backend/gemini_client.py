"""Shared Gemini API key pool with round-robin selection and bounded failover."""
import threading
import httpx
from .ai_quota import AIQuotaExceeded

_quota_manager = None

def configure_quota_manager(manager):
    global _quota_manager
    _quota_manager = manager

_lock = threading.Lock()
_next_key = 0
_stats = {}

class GeminiPoolError(RuntimeError):
    pass

def unique_keys(api_keys):
    return tuple(dict.fromkeys(str(key).strip() for key in (api_keys or ()) if key and str(key).strip()))

def ordered_keys(api_keys, cursor=0):
    keys = unique_keys(api_keys)
    if not keys:
        return ()
    start = cursor % len(keys)
    return keys[start:] + keys[:start]

def key_pool_status(api_keys):
    keys = unique_keys(api_keys)
    with _lock:
        rows = []
        for index, _key in enumerate(keys):
            stats = _stats.get(index, {})
            rows.append({"label": f"Key {index + 1}", "configured": True,
                "requests": stats.get("requests", 0), "successes": stats.get("successes", 0),
                "failures": stats.get("failures", 0), "last_error": stats.get("last_error")})
        return {"configured": len(keys), "rotation": "round_robin_with_failover",
                "keys": rows, "secrets_exposed": False}

async def generate_content(model, prompt, generation_config, api_keys):
    """Make one Gemini request; each unique key is tried at most once."""
    global _next_key
    keys = unique_keys(api_keys)
    if not keys:
        raise GeminiPoolError("Set GEMINI_API_KEY (or GEMINI_API_KEY_2 through GEMINI_API_KEY_4) in the environment.")
    with _lock:
        start = _next_key % len(keys)
        _next_key = (_next_key + 1) % len(keys)
    ordered = ordered_keys(keys, start)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    errors = []
    async with httpx.AsyncClient(timeout=35) as client:
        for key in ordered:
            index = keys.index(key)
            with _lock:
                row = _stats.setdefault(index, {"requests": 0, "successes": 0, "failures": 0, "last_error": None})
                row["requests"] += 1
            reserved = False
            output_tokens = int((generation_config or {}).get("maxOutputTokens", 0) or 0)
            reserved_tokens = output_tokens + max(1, len(str(prompt)) // 4)
            try:
                if _quota_manager:
                    _quota_manager.reserve("gemini", model, reserved_tokens)
                    reserved = True
                response = await client.post(url, headers={"x-goog-api-key": key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": generation_config})
                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict):
                    raise ValueError("Gemini returned a non-object response.")
                candidates = body.get("candidates") or []
                parts = (candidates[0].get("content") or {}).get("parts", []) if candidates and isinstance(candidates[0], dict) else []
                if not any(isinstance(part, dict) and str(part.get("text", "")).strip()
                           for part in parts):
                    raise ValueError("Gemini returned an empty or blocked candidate response.")
                metadata = body.get("usageMetadata") or {}
                if _quota_manager and reserved:
                    _quota_manager.record("gemini", model, "success", {
                        "prompt_tokens": metadata.get("promptTokenCount"),
                        "completion_tokens": metadata.get("candidatesTokenCount"),
                        "total_tokens": metadata.get("totalTokenCount"),
                    }, rate_limits={
                        "requests_limit": response.headers.get("x-ratelimit-limit-requests"),
                        "requests_remaining": response.headers.get("x-ratelimit-remaining-requests"),
                        "requests_reset": response.headers.get("x-ratelimit-reset-requests"),
                        "tokens_limit": response.headers.get("x-ratelimit-limit-tokens"),
                        "tokens_remaining": response.headers.get("x-ratelimit-remaining-tokens"),
                        "tokens_reset": response.headers.get("x-ratelimit-reset-tokens"),
                    }, max_tokens=reserved_tokens)
                    reserved = False
                with _lock:
                    row["successes"] += 1
                    row["last_error"] = None
                return body
            except AIQuotaExceeded as exc:
                raise GeminiPoolError(str(exc)) from None
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                message = f"HTTP {status}"
                if _quota_manager and reserved:
                    _quota_manager.record("gemini", model,
                        "rate_limited" if status == 429 else "error",
                        rate_limits={
                            "retry_after_seconds": exc.response.headers.get("retry-after"),
                            "requests_limit": exc.response.headers.get("x-ratelimit-limit-requests"),
                            "requests_remaining": exc.response.headers.get("x-ratelimit-remaining-requests"),
                            "requests_reset": exc.response.headers.get("x-ratelimit-reset-requests"),
                            "tokens_limit": exc.response.headers.get("x-ratelimit-limit-tokens"),
                            "tokens_remaining": exc.response.headers.get("x-ratelimit-remaining-tokens"),
                            "tokens_reset": exc.response.headers.get("x-ratelimit-reset-tokens"),
                        },
                        error=message, max_tokens=reserved_tokens)
                    reserved = False
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = message
                errors.append(f"Key {index + 1}: {message}")
                if status == 429:
                    raise GeminiPoolError("Gemini rate limit reached. The project-level cooldown is active; other keys are not retried because keys in one Google project share quota.") from None
                if status in (400, 404, 422):
                    raise GeminiPoolError(f"Gemini rejected the request ({message}); no key rotation was attempted.") from None
            except httpx.RequestError as exc:
                message = type(exc).__name__
                if _quota_manager and reserved:
                    _quota_manager.record("gemini", model, "error", error=message, max_tokens=reserved_tokens)
                    reserved = False
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = message
                errors.append(f"Key {index + 1}: network error ({message})")
            except (ValueError, TypeError):
                if _quota_manager and reserved:
                    _quota_manager.record("gemini", model, "error", error="invalid_response", max_tokens=reserved_tokens)
                    reserved = False
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = "Invalid response"
                raise GeminiPoolError("Gemini returned an invalid response.") from None
    raise GeminiPoolError("All configured Gemini keys failed after bounded failover: " + "; ".join(errors))
