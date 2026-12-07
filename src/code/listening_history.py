"""Bounded candidate exclusion over a seven-day ListenBrainz scrobble window.

No raw history is returned to the model. Completeness refers to the reported
window, not unscrobbled playback or a transactional snapshot of the service.
"""
from __future__ import annotations

import time
from uuid import UUID
from tool_result import ToolFailure

PAGE_SIZE = 100
MAX_PAGES = 10
WINDOW_SECONDS = 7 * 86400
CANDIDATE_SCHEMA = {"type": "array", "minItems": 1, "maxItems": 25,
    "items": {"type": "object", "properties": {
        "mbid": {"type": "string", "format": "uuid"},
        "title": {"type": "string", "minLength": 1, "maxLength": 500},
        "artist": {"type": "string", "minLength": 1, "maxLength": 500}},
        "required": ["mbid", "title", "artist"], "additionalProperties": False}}


def _id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _text(value):
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def check_candidates(fetch, candidates, *, now=None):
    """Scan backwards with a one-second overlap, never skipping timestamp ties.

    A saturated single-timestamp page cannot be safely advanced with the API's
    exclusive cursor. Stop incomplete instead. Each request is bounded; the
    first page anchors a rolling window to the current whole Unix second.
    """
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 25:
        raise ValueError("candidates must contain 1–25 catalog recordings")
    wanted = {}
    for item in candidates:
        if not isinstance(item, dict) or set(item) != {"mbid", "title", "artist"}:
            raise ValueError("Each candidate requires mbid, title and artist")
        mid = _id(item["mbid"])
        pair = (_text(item["title"]), _text(item["artist"]))
        if not mid or not all(pair) or any(len(item[k]) > 500 for k in ("title", "artist")) or mid in wanted:
            raise ValueError("Candidates require distinct recording UUIDs and nonempty titles/artists")
        wanted[mid] = pair
    end = int(time.time() if now is None else now)
    start = end - WINDOW_SECONDS
    cursor = end + 1
    matches = set()
    unmapped = False
    complete = False
    reason = "page_limit"
    pages = 0
    for _ in range(MAX_PAGES):
        raw = fetch({"count": PAGE_SIZE, "max_ts": cursor})
        pages += 1
        payload = raw.get("payload") if isinstance(raw, dict) else None
        rows = payload.get("listens") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ToolFailure("ListenBrainz returned invalid window data", "fatal")
        timestamps = [r.get("listened_at") if isinstance(r, dict) else None for r in rows]
        if (any(type(ts) is not int or ts < 0 or ts >= cursor for ts in timestamps)
                or timestamps != sorted(timestamps, reverse=True)):
            raise ToolFailure("ListenBrainz returned invalid or unordered window timestamps", "fatal")
        for row in rows:
            if row["listened_at"] < start:
                continue
            meta = row.get("track_metadata")
            if not isinstance(meta, dict):
                raise ToolFailure("ListenBrainz returned invalid window track metadata", "fatal")
            pair = (_text(meta.get("track_name")), _text(meta.get("artist_name")))
            if not all(pair):
                raise ToolFailure("ListenBrainz returned incomplete window track metadata", "fatal")
            mapping = meta.get("mbid_mapping") or {}
            extra = meta.get("additional_info") or {}
            if not isinstance(mapping, dict) or not isinstance(extra, dict):
                raise ToolFailure("ListenBrainz returned invalid window mapping", "fatal")
            mapped = _id(mapping.get("recording_mbid"))
            submitted = _id(extra.get("recording_mbid"))
            unmapped |= mapped is None
            for mid, candidate_pair in wanted.items():
                if mid in (mapped, submitted) or pair == candidate_pair:
                    matches.add(mid)
        # A short page is exhaustion. A strictly older row also proves all
        # window timestamps were traversed; equality with cutoff is not enough.
        if len(rows) < PAGE_SIZE or timestamps[-1] < start:
            complete, reason = True, "window_traversed"
            break
        next_cursor = timestamps[-1] + 1
        if next_cursor >= cursor:
            reason = "timestamp_boundary_saturated"
            break
        cursor = next_cursor
    return {"from_ts": start, "to_ts": end, "window_complete": complete,
            "coverage_reason": reason, "pages": pages,
            "unmapped_listens_present": unmapped,
            "checks": [{"mbid": mid, "status": "recent_match" if mid in matches else
                        "not_found_in_scrobbles" if complete else "unknown"} for mid in wanted],
            "warning": "Only reported scrobbles checked by recording MBID and normalized title/artist; "
                       "missing scrobbles, aliases, mapping errors and concurrent changes limit certainty. "
                       "Never claim exclusion for unknown candidates or an incomplete window."}
