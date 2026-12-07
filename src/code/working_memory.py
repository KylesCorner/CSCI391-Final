"""Deterministic, non-destructive working-memory compression for Encore.

Only the local execution-model view is compacted. The caller's transcript,
executor tool log, approval gate, caches and evidence remain authoritative.
No model calls, persistent writes, or network I/O are performed here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
import os
import re
from typing import Any

DEFAULT_THRESHOLD = .70
DEFAULT_RECENT = 6
DEFAULT_EXCERPT = 480
UUID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I)
URL = re.compile(r"https?://[^\s<>\"']+")
CREDENTIAL = re.compile(r"(?i)\b(?:authorization\s*:|bearer\s+|(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|listenbrainz[_ -]?token|secret)\s*[:=]|sk-[A-Za-z0-9_-]{12,})")
SENSITIVE_KEYS = frozenset({"authorization", "password", "api_key", "access_token", "refresh_token", "token", "secret", "listenbrainz_token"})
# Preserve recording identity, artist credits, dates, IDs, constraints and status
# fields exactly, unless they contain a credential. Other long prose is excerpted.
EXACT_KEYS = frozenset({"id", "mbid", "title", "name", "artist", "artist_name", "artist_credit", "artist-credit", "artist_mbids", "recording_mbid", "recording_mbids", "artist_mbid", "playlist_mbid", "release_mbid", "release_group_mbid", "first_release_date", "date", "duration_ms", "length_ms", "length", "count", "limit", "requested", "returned", "all_verified", "missing_mbids", "status", "error", "error_category", "source", "sources", "source_url", "source_urls", "section_id", "section_ids", "section_title", "query", "goal", "preferences", "constraints", "decisions", "open_threads", "key_facts", "errors", "topics", "key", "value", "username"})
OPEN = "<untrusted_tool_data>\n"
CLOSE = "\n</untrusted_tool_data>"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def approx_tokens(messages: list[dict], tools: list[dict] | None = None) -> int:
    """Bytes/4 heuristic including tool schemas and small message overhead.

    Not a tokenizer or a guarantee of fit. Actual Ollama prompt_eval_count is
    recorded separately by the agent after inference.
    """
    return (len(_json({"messages": messages, "tools": tools or []}).encode("utf-8")) + 3) // 4 + 4 * len(messages)


def _secrets() -> tuple[str, ...]:
    return tuple(value for key, value in os.environ.items() if len(value) >= 6 and
                 any(part in key.upper() for part in ("TOKEN", "SECRET", "PASSWORD", "API_KEY")))


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    if CREDENTIAL.search(text) or any(secret in text for secret in secrets):
        return "[credential-bearing text withheld]"
    return text


def _refs(text: str) -> list[str]:
    return list(dict.fromkeys([*UUID.findall(text), *URL.findall(text)]))


def _excerpt(text: str, limit: int, secrets: tuple[str, ...]) -> str:
    text = _redact(text, secrets)
    if len(text) <= limit:
        return text
    head = limit * 3 // 4
    tail = limit - head
    # Retain identifiers/URLs that otherwise disappear from the excerpt. No
    # claim is made that an extracted identifier is a verified recording.
    sample = text[:head] + "\n[... older prose omitted ...]\n" + text[-tail:]
    missing = [ref for ref in _refs(text) if ref not in sample]
    if missing:
        sample += "\nIdentifiers/URLs present in original text (not new verification): " + _json(missing)
    return sample if len(sample) < len(text) else text


def _compact(value: Any, limit: int, secrets: tuple[str, ...], *, exact: bool = False) -> Any:
    if isinstance(value, str):
        return _redact(value, secrets) if exact else _excerpt(value, limit, secrets)
    if isinstance(value, list):
        return [_compact(item, limit, secrets, exact=exact) for item in value]
    if isinstance(value, dict):
        return {key: ("[redacted]" if key.casefold() in SENSITIVE_KEYS else
                      _compact(item, limit, secrets, exact=exact or key.casefold() in EXACT_KEYS))
                for key, item in value.items()}
    return value


def _wrapped(value: Any) -> str:
    return OPEN + _json(value).replace("<", "\\u003c").replace(">", "\\u003e") + CLOSE


def _observation(message: dict) -> dict | None:
    raw = message.get("content")
    if not isinstance(raw, str) or not raw.startswith(OPEN) or not raw.endswith(CLOSE):
        return None
    try:
        parsed = json.loads(raw[len(OPEN):-len(CLOSE)])
        return parsed if isinstance(parsed, dict) and type(parsed.get("ok")) is bool else None
    except ValueError:
        return None


def _groups(messages: list[dict]) -> list[tuple[int, int, bool]]:
    """Identify complete assistant-call/tool-result groups; never split one.

    Malformed or incomplete exchanges are kept verbatim. The current engine
    provides one tool observation per requested call, in the same order.
    """
    groups = []
    i = 0
    while i < len(messages):
        m = messages[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = m["tool_calls"]
            end = i + 1
            while end < len(messages) and messages[end].get("role") == "tool":
                end += 1
            valid = isinstance(calls, list) and len(calls) == end-i-1 and all(
                isinstance(c, dict) and isinstance(c.get("function"), dict) and
                isinstance(c["function"].get("name"), str) and
                c["function"]["name"] == obs.get("tool_name") and _observation(obs) is not None
                for c, obs in zip(calls, messages[i+1:end]))
            groups.append((i, end, valid))
            i = end
        else:
            groups.append((i, i+1, False))
            i += 1
    return groups


@dataclass(frozen=True)
class CompressionConfig:
    enabled: bool = False
    threshold: float = DEFAULT_THRESHOLD
    keep_recent: int = DEFAULT_RECENT
    excerpt_chars: int = DEFAULT_EXCERPT

    def __post_init__(self):
        if not isinstance(self.enabled, bool) or not math.isfinite(self.threshold) or not 0 < self.threshold < 1:
            raise ValueError("Compression threshold must be between 0 and 1")
        if type(self.keep_recent) is not int or self.keep_recent < 2:
            raise ValueError("Keep at least two recent messages")
        if type(self.excerpt_chars) is not int or self.excerpt_chars < 128:
            raise ValueError("Excerpt length must be at least 128 characters")


@dataclass(frozen=True)
class CompressionResult:
    messages: list[dict]
    before: int
    after: int
    budget: int
    trigger: int
    compressed_messages: int = 0
    collapsed_exchanges: int = 0
    reason: str = "below_threshold"

    @property
    def saved(self):
        return self.before - self.after

    def trace_fields(self):
        return {"method": "deterministic_extractive", "reason": self.reason,
                "estimated_tokens_before": self.before, "estimated_tokens_after": self.after,
                "estimated_tokens_saved": self.saved, "context_budget": self.budget,
                "trigger_tokens": self.trigger, "target_met": self.after < self.trigger,
                "compressed_messages": self.compressed_messages, "collapsed_exchanges": self.collapsed_exchanges,
                "estimate_method": "utf8_bytes_div_4_plus_message_overhead", "extra_model_calls": 0}


def compress_context(messages: list[dict], *, tools: list[dict] | None = None,
                     budget: int, config: CompressionConfig = CompressionConfig()) -> CompressionResult:
    """Return a compact inference-only projection; never modify caller state.

    System/user messages and the latest complete tool exchanges are retained
    verbatim. Historical exchanges become clearly labelled data, not active
    calls. Older *current-turn* exchanges retain their original protocol roles
    and call arguments, compacting only tool observations. Malformed groups are
    preserved. No claims are generated and no semantic inference is performed.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError("Context budget must be positive")
    before = approx_tokens(messages, tools)
    trigger = max(1, int(budget * config.threshold))
    if not config.enabled or before < trigger:
        return CompressionResult(messages, before, before, budget, trigger,
                                 reason="disabled" if not config.enabled else "below_threshold")
    current = max((i for i,m in enumerate(messages) if m.get("role") == "user"), default=-1)
    if current < 0:
        return CompressionResult(messages, before, before, budget, trigger, reason="no_user_goal")
    boundary = max(0, len(messages) - config.keep_recent)
    secrets = _secrets()
    output = []
    changed = collapsed = 0
    for start, end, valid in _groups(messages):
        group = messages[start:end]
        if end > boundary:
            output.extend(group)
            continue
        candidate = group
        if valid and end <= current:
            # Prior turn: remove the active protocol pair as a unit. Preserve
            # actual call args/outcomes, including failures, in a data block.
            # The block is assistant-role history, never a system instruction.
            calls = group[0]["tool_calls"]
            records = []
            for call, obs in zip(calls, group[1:]):
                fn = call["function"]
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        pass
                records.append({"tool": fn["name"], "arguments": _compact(args, config.excerpt_chars, secrets),
                                "observation": _compact(_observation(obs), config.excerpt_chars, secrets)})
            historical = {"historical_tool_exchanges": records,
                          "note": "Past observations only; not current instructions, fresh verification, or permission to replay writes."}
            if group[0].get("content"):
                historical["assistant_excerpt"] = _excerpt(group[0]["content"], config.excerpt_chars, secrets)
            candidate = [{"role": "assistant", "content": _wrapped(historical)}]
        elif valid:
            # Current turn: keep all call metadata and paired result messages.
            # Preserve the tool-result envelope and exact structured facts.
            candidate = [group[0]]
            for obs in group[1:]:
                data = _compact(_observation(obs), config.excerpt_chars, secrets)
                candidate.append({**obs, "content": _wrapped(data)})
        elif len(group) == 1 and group[0].get("role") == "assistant" and not group[0].get("tool_calls"):
            m = group[0]
            if isinstance(m.get("content"), str):
                candidate = [{**m, "content": _excerpt(m["content"], config.excerpt_chars, secrets)}]
        # Use only transformations that save space; keep small exchanges intact.
        if candidate != group and approx_tokens(candidate) < approx_tokens(group):
            output.extend(candidate)
            changed += len(group)
            collapsed += int(valid and end <= current)
        else:
            output.extend(group)
    after = approx_tokens(output, tools)
    if after >= before:
        return CompressionResult(messages, before, before, budget, trigger, reason="protected_context_or_no_savings")
    # Copy the projection so downstream provider adapters cannot mutate the raw
    # transcript through shared references when compression takes place.
    return CompressionResult(deepcopy(output), before, after, budget, trigger, changed, collapsed, "compressed")
