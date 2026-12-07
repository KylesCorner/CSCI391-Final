"""Conservative artist-only fallback guard for a single catalog turn.

This is deliberately not a general intent parser. It activates only for simple
explicit artist-list requests after the artist catalog operation fails. The
provider independently checks the credited artist MBID on browse results.
"""
from __future__ import annotations

import re
from uuid import UUID


def _norm(value):
    return " ".join(value.casefold().split()) if isinstance(value, str) else ""


def _id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def artist_only_name(prompt):
    match = re.fullmatch(
        r"\s*(?:please\s+)?(?:find|list|show(?:\s+me)?|give\s+me|recommend)\s+"
        r"(?:[\w-]+\s+){0,7}(?:recordings|tracks|songs)\s+by\s+(.+?)\s*[.?!]?\s*",
        prompt, re.IGNORECASE,
    )
    if not match:
        return None
    name = re.split(r"\s+(?:with\s+(?:their\s+)?(?:verified\s+)?(?:recording\s+)?mbids?\b|"
                    r"including\s+(?:their\s+)?(?:verified\s+)?(?:recording\s+)?mbids?\b)",
                    match.group(1), maxsplit=1, flags=re.IGNORECASE)[0].strip(" .?!\"'")
    # Compound requests, lists and questions need normal reasoning.
    if not name or len(name) > 100 or re.search(r"[;\n,]|\band then\b|\bversus\b|\bcompare\b", name, re.I):
        return None
    return name


class ArtistFallbackGuard:
    def __init__(self, prompt, trace=None):
        self.name = artist_only_name(prompt)
        self.trace = trace
        self.ids = set()
        self.artist_id = None
        self.active = False
        self.candidates = set()
        self.failed_artist_id = None

    def emit(self, **fields):
        if self.trace is not None:
            self.trace.emit("catalog_fallback_guard", **fields)

    def _error(self, tool, message):
        self.emit(status="blocked", tool=tool)
        return {"ok": False, "tool": tool, "error": message, "error_category": "input"}

    def before(self, name, args):
        if not self.active:
            return None
        if name == "musicbrainz_search_recordings":
            return self._error(name, "Artist-specific retrieval failed. Do not substitute a recording-title search. Return fewer verified results or explain the limitation.")
        if name in {"musicbrainz_get_artist_recordings", "get_top_recordings_for_artist"}:
            if not self.artist_id or _id(args.get("artist_mbid")) != self.artist_id:
                return self._error(name, "Fallback must use the originally resolved artist MBID.")
            if name == "musicbrainz_get_artist_recordings" and self.failed_artist_id == self.artist_id:
                return self._error(name, "The bounded artist-catalog retrieval already failed this turn; do not replay it.")
        if name == "musicbrainz_find_recordings" and (not self.artist_id or _norm(args.get("artist")) != _norm(self.name)):
            return self._error(name, "Fallback must retain the original artist constraint.")
        if name == "musicbrainz_lookup_recording" and not self.artist_id:
            return self._error(name, "Resolve the original artist before verifying recordings.")
        if name == "verify_recordings":
            ids = args.get("recording_mbids", [])
            if not isinstance(ids, list) or not ids or any(_id(value) not in self.candidates for value in ids):
                return self._error(name, "Verify only recordings already shown to credit the original artist in this turn.")
        return None

    def observe(self, name, args, result):
        if not self.name:
            return result
        data = result.get("data", {}) if result.get("ok") else {}
        if name == "musicbrainz_search_artists" and isinstance(data, dict) and _norm(args.get("query")) == _norm(self.name):
            self.ids.update(_id(row.get("mbid")) for row in data.get("artists", [])
                            if isinstance(row, dict) and _norm(row.get("name")) == _norm(self.name) and _id(row.get("mbid")))
        if name == "musicbrainz_get_artist_recordings":
            requested = _id(args.get("artist_mbid"))
            if requested and self.ids == {requested}:
                self.artist_id = requested
            if not result.get("ok"):
                self.active = True
                self.failed_artist_id = requested
                self.emit(status="activated", reason="artist_catalog_failure", identity_resolved=bool(self.artist_id))
        if not self.artist_id or not isinstance(data, dict):
            return result
        if name in {"musicbrainz_get_artist_recordings", "musicbrainz_find_recordings", "get_top_recordings_for_artist", "musicbrainz_search_recordings", "verify_recordings"}:
            rows = data.get("recordings")
            if not isinstance(rows, list):
                return result
            matching = [r for r in rows if isinstance(r, dict) and self.artist_id in (r.get("artist_mbids") or [])]
            if self.active and len(matching) != len(rows):
                # Reject a contaminated fallback, rather than alter its success
                # certificate or accidentally permit the wrong artist in writes.
                return self._error(name, "Fallback returned recordings without the original credited artist MBID; do not use these results.")
            self.candidates.update(_id(row.get("mbid")) for row in matching if _id(row.get("mbid")))
        elif self.active and name == "musicbrainz_lookup_recording":
            if self.artist_id not in (data.get("artist_mbids") or []):
                return self._error(name, "This recording does not credit the originally resolved artist.")
            if _id(data.get("mbid")):
                self.candidates.add(_id(data.get("mbid")))
        return result

    @property
    def no_safe_results(self):
        return self.active and not self.candidates
