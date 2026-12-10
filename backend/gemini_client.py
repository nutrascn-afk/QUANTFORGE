"""Shared Gemini API key pool with round-robin selection and bounded failover."""
import threading
import httpx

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
        raise GeminiPoolError("Set GEMINI_API_KEY and optionally GEMINI_API_KEY_2 through GEMINI_API_KEY_4 in the environment.")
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
            try:
                response = await client.post(url, headers={"x-goog-api-key": key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": generation_config})
                response.raise_for_status()
                body = response.json()
                with _lock:
                    row["successes"] += 1
                    row["last_error"] = None
                return body
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                message = f"HTTP {status}"
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = message
                errors.append(f"Key {index + 1}: {message}")
                if status in (400, 404, 422):
                    raise GeminiPoolError(f"Gemini rejected the request ({message}); no key rotation was attempted.") from None
            except httpx.RequestError as exc:
                message = type(exc).__name__
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = message
                errors.append(f"Key {index + 1}: network error ({message})")
            except (ValueError, TypeError):
                with _lock:
                    row["failures"] += 1
                    row["last_error"] = "Invalid response"
                raise GeminiPoolError("Gemini returned an invalid response.") from None
    raise GeminiPoolError("All configured Gemini keys failed after bounded failover: " + "; ".join(errors))
