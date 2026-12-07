"""Readable catalog diagnostics with credential scrubbing and bounded summaries.

Private listening history, full model messages and Wikipedia prose are not traced.
"""
import json
import os
import time
from pathlib import Path
from uuid import uuid4
from trace_scope import trace_fields


class Trace:
    def __init__(self, directory: Path | str = "traces"):
        self.run_id = uuid4().hex
        self.path = Path(directory) / f"{self.run_id}.jsonl"

    def emit(self, event: str, **fields) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # session_id remains stable even when run_id is the resumed pipeline ID.
        record = {"event":event, "run_id":self.run_id, "timestamp":time.time(),
                  "agent":"single_agent", "stage":"turn", **trace_fields(), **fields,
                  "session_id":self.run_id}
        # Restrict permissions even when the process umask is permissive. A new
        # random trace filename is chosen for every Trace instance.
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os,'O_NOFOLLOW',0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(),0o600)
            stream.write(json.dumps(scrub(record)) + "\n")


def scrub(value):
    """Remove configured secrets even when embedded in an ordinary text field."""
    if isinstance(value, str):
        for key, secret in os.environ.items():
            sensitive = any(part in key.upper() for part in ("TOKEN", "SECRET", "PASSWORD", "API_KEY"))
            if sensitive and secret and len(secret) >= 6:
                value = value.replace(secret, "[redacted]")
        # Unknown credential values with recognizable labels are also excluded.
        lowered = value.casefold()
        if any(marker in lowered for marker in ("bearer ", "authorization:", "api_key=", "access_token=")):
            return "[redacted credential-bearing text]"
        return value[:1000]
    if isinstance(value, dict):
        sensitive_fields = {"authorization", "password", "api_key", "access_token",
                            "refresh_token", "token", "secret"}
        return {key: "[redacted]" if str(key).casefold() in sensitive_fields else scrub(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(item) for item in value]
    return value


def sanitized_arguments(arguments, *, tool=None):
    # Public catalog fields are useful debugging evidence. Other providers keep
    # redacted strings so private usernames, listens and MCP content stay out.
    if not isinstance(arguments, dict):
        return "[invalid arguments]"
    public_catalog = isinstance(tool, str) and tool.startswith("musicbrainz_")
    safe_keys = {"query", "title", "artist", "mbid", "artist_mbid", "limit", "count", "topic_within_article"}
    return {key: scrub(value) if public_catalog or type(value) in (int, float, bool) else "[redacted]"
            for key, value in arguments.items()
            if key in safe_keys}


def result_summary(tool, result):
    """Enough public catalog evidence to diagnose relevance, never a raw dump."""
    summary = {"ok": result.get("ok")}
    if not result.get("ok"):
        summary["error"] = scrub(str(result.get("error", "Unknown tool error")))
        summary["error_category"] = result.get("error_category", "fatal")
        if result.get("error_details"):
            from tool_result import diagnostic_details
            summary["error_details"] = scrub(diagnostic_details(result["error_details"]))
        return summary
    data = result.get("data")
    if not isinstance(data, dict):
        return summary
    if tool.startswith("musicbrainz_"):
        for field in ("query", "artist_mbid", "requested", "returned", "total_matches", "warning",
                      "match_criteria"):
            if field in data:
                summary[field] = scrub(data[field])
        for collection, fields in (
            ("artists", ("mbid", "name", "type", "country", "disambiguation")),
            ("recordings", ("mbid", "title", "artist", "artist_mbids", "first_release_date")),
        ):
            if isinstance(data.get(collection), list):
                summary[collection + "_count"] = len(data[collection])
                summary[collection + "_preview"] = [
                    {key: scrub(record[key]) for key in fields if key in record}
                    for record in data[collection][:5] if isinstance(record, dict)
                ]
        if "mbid" in data:  # Single lookup result.
            summary["record"] = scrub({key: data[key] for key in
                ("mbid", "title", "name", "artist", "artist_mbids") if key in data})
    else:
        for field in ("returned", "requested", "available"):
            if field in data and type(data[field]) in (bool, int):
                summary[field] = data[field]
    return summary


def untrusted_context(data):
    """Escape delimiter characters inside JSON, so content cannot close the block."""
    encoded = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
    return "<untrusted_tool_data>\n" + encoded + "\n</untrusted_tool_data>"
