"""Bounded, synchronous read-only HTTP recovery. Never use for mutations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
import math
import random
import time

import httpx

from tool_result import ToolFailure, request_failure

class NoContent(dict):
    """Empty dict-compatible marker for an actual HTTP 204, not an empty JSON object."""


RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
RETRYABLE_TRANSPORT = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 1.0
    max_wait_s: float = 10.0  # cumulative sleep budget per read, excluding I/O and MB throttle
    jitter_s: float = 0.25

    def __post_init__(self):
        if type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 5:
            raise ValueError("max_attempts must be 1–5")
        for value in (self.base_delay_s, self.max_wait_s, self.jitter_s):
            if not math.isfinite(value) or value < 0:
                raise ValueError("Retry delays must be finite and nonnegative")


class RetryCooldown:
    """Per-client provider gate for Retry-After delays that were not slept.

    Prevent a subsequent logical tool call from immediately bypassing an
    outstanding Retry-After. This is not a cross-process rate limiter.
    """
    def __init__(self, clock=None):
        self.clock = clock or time.monotonic
        self._until = {}

    def defer(self, provider, seconds, status):
        if seconds is not None and seconds > 0:
            until = self.clock() + seconds
            previous = self._until.get(provider)
            if previous is None or until > previous[0]:
                self._until[provider] = (until, status)

    def remaining(self, provider):
        entry = self._until.get(provider)
        if entry is None:
            return None
        remaining = entry[0] - self.clock()
        if remaining <= 0:
            self._until.pop(provider, None)
            return None
        return remaining, entry[1]


def retry_after_seconds(value, now):
    if not value:
        return None
    try:
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) and seconds >= 0 else None
    except (ValueError, TypeError):
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return max(0.0, dt.timestamp() - now())
        except (TypeError, ValueError, OverflowError, OSError):
            return None


def read_json(send, *, provider, trace=None, policy=None, sleep=None, now=None,
              random_uniform=None, timeout_seconds=None, expected_type=None, cooldown=None, endpoint=None):
    """Execute a GET callback. ``send`` includes any required provider rate limit.

    Only explicitly retryable HTTP/transport failures are retried. JSON decoding
    and shape errors are terminal. Never shorten Retry-After to fit our budget.
    Successful returns may be arrays (some ListenBrainz endpoints return lists).
    No request URLs, headers, payloads, response bodies or exception strings in traces.
    """
    policy = policy or RetryPolicy()
    sleep = sleep or time.sleep
    now = now or time.time
    random_uniform = random_uniform or random.uniform
    waited = 0.0

    def emit(event, **fields):
        if trace is not None:
            trace.emit(event, provider=provider, operation="read", **({"endpoint": endpoint} if endpoint else {}), **fields)

    blocked = cooldown.remaining(provider) if cooldown is not None else None
    if blocked is not None:
        remaining, status = blocked
        emit("provider_recovery", outcome="cooldown", attempts=0, status_code=status,
             remaining_s=round(remaining, 3), total_delay_s=0)
        error = ToolFailure(f"{provider} read deferred while an earlier Retry-After is outstanding.",
                            "transient", details={"service": provider, "operation": "read",
                                                   "status_code": status, "attempt": 0})
        error.retry_outcome = "cooldown"
        raise error

    for attempt in range(1, policy.max_attempts + 1):
        status = None
        retry_after = None
        media = "unknown"
        try:
            response = send()
            status = response.status_code
            # Bucket media type; never log untrusted header values or bodies.
            header = getattr(response, "headers", {}).get("Content-Type", "")
            content_type = header.split(";", 1)[0].strip().lower() if isinstance(header, str) else ""
            media = ("json" if content_type == "application/json" or content_type.endswith("+json")
                     else "html" if content_type == "text/html" else "other" if content_type else "missing")
            if not 200 <= status < 300:
                response.raise_for_status()
            data = NoContent() if status == 204 else response.json()
            if expected_type is not None and not isinstance(data, expected_type):
                raise ValueError("Unexpected JSON response shape")
        except (httpx.HTTPError, ValueError) as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                retry_after = retry_after_seconds(exc.response.headers.get("Retry-After"), now)
                retryable = status in RETRYABLE_STATUS
                reason = "rate_limited" if status == 429 else "http_status"
            else:
                retryable = isinstance(exc, RETRYABLE_TRANSPORT)
                reason = "transport" if retryable else "invalid_response" if isinstance(exc, ValueError) else "http_error"
            timeout = timeout_seconds
            if callable(timeout_seconds):
                timeout = timeout_seconds(exc)
            error = request_failure(provider, "read", exc, timeout_seconds=timeout, attempt=attempt)
            if status is not None:
                error.details["status_code"] = status
                error.details["response_media"] = media
            if endpoint:
                error.details["endpoint"] = endpoint
            emit("provider_attempt", attempt=attempt, status="error", status_code=status,
                 response_media=media, exception_type=type(exc).__name__,
                 reason=reason, error_category=error.category)
            if not retryable or attempt == policy.max_attempts:
                emit("provider_recovery", outcome="exhausted" if retryable else "not_retryable",
                     attempts=attempt, status_code=status, total_delay_s=round(waited, 3))
                if retryable and cooldown is not None:
                    cooldown.defer(provider, retry_after, status)
                error.retry_outcome = "exhausted" if retryable else "not_retryable"
                raise error from None
            delay = policy.base_delay_s * 2 ** (attempt - 1) + random_uniform(0, policy.jitter_s)
            if retry_after is not None:
                delay = max(delay, retry_after)
            if waited + delay > policy.max_wait_s:
                emit("provider_recovery", outcome="wait_budget_exceeded", attempts=attempt,
                     status_code=status, total_delay_s=round(waited, 3))
                if cooldown is not None:
                    cooldown.defer(provider, retry_after, status)
                error.retry_outcome = "wait_budget_exceeded"
                raise error from None
            emit("provider_retry", attempt=attempt, next_attempt=attempt+1,
                 max_attempts=policy.max_attempts, status_code=status,
                 delay_s=round(delay, 3), reason=reason)
            sleep(delay)
            waited += delay
        else:
            emit("provider_attempt", attempt=attempt, status="ok", status_code=status, response_media=media)
            if attempt > 1:
                emit("provider_recovery", outcome="recovered", attempts=attempt,
                     status_code=status, total_delay_s=round(waited, 3))
            return data
    raise AssertionError("unreachable retry state")
