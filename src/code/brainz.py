
"""Encore's read-only MusicBrainz and ListenBrainz agent tools."""
from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from dotenv import load_dotenv
from tool_result import ToolFailure, failure, request_failure
from provider_retry import RetryCooldown, RetryPolicy, read_json

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

_MB_LOCK = threading.Lock()
_MB_NEXT = 0.0

# Provider-neutral specifications used by the agent.
_TOOL_SPECS = [
    ("musicbrainz_search_artists", "Search artist names in MusicBrainz.", {"query": "string", "limit": "integer"}, ["query"]),
    ("musicbrainz_search_recordings", "Broad discovery search. A bare query searches recording TITLES, not performers. Do not use this for recordings BY a named artist; resolve the artist MBID and use musicbrainz_get_artist_recordings.", {"query": "string", "limit": "integer"}, ["query"]),
    ("musicbrainz_get_artist_recordings", "Find recordings BY a resolved artist MBID, checking recording artist credits. Use after musicbrainz_search_artists when the user names an artist but no song title. Returns distinct MBIDs and song titles; do not use for an exact title search or claim these are ranked top tracks.", {"artist_mbid": "string", "limit": "integer"}, ["artist_mbid"]),
    ("musicbrainz_find_recordings", "Find recordings matching an exact title AND a specific artist. Prefer this when both are provided.", {"title": "string", "artist": "string", "limit": "integer"}, ["title", "artist"]),
    ("musicbrainz_lookup_artist", "Look up an artist by MusicBrainz ID (MBID).", {"mbid": "string"}, ["mbid"]),
    ("musicbrainz_lookup_recording", "Look up a recording and its releases by MBID.", {"mbid": "string"}, ["mbid"]),
    ("listenbrainz_recent_listens", "Retrieve a user's recent listens.", {"username": "string", "count": "integer"}, ["username"]),
    ("listenbrainz_top_artists", "Retrieve a user's top artists.", {"username": "string", "count": "integer", "time_range": "string"}, ["username"]),
    ("listenbrainz_recommend_recordings", "Retrieve a user's recommended recording MBIDs (not resolved titles).", {"username": "string", "count": "integer", "artist_type": "string"}, ["username"]),
    ("listenbrainz_sitewide_top_artists", "Retrieve sitewide top artists.", {"count": "integer", "time_range": "string"}, []),
]


def tool_definitions() -> list[dict[str, Any]]:
    """Return JSON-schema-like function definitions for the agent."""
    avoid = {
        "musicbrainz_search_artists": "a resolved artist MBID is already known",
        "musicbrainz_search_recordings": "the task is recordings by a named performer",
        "musicbrainz_get_artist_recordings": "popularity-ranked tracks or an exact title match are needed",
        "musicbrainz_find_recordings": "the user has not supplied both title and artist",
        "musicbrainz_lookup_artist": "searching an unresolved artist name",
        "musicbrainz_lookup_recording": "searching without a verified recording MBID",
        "listenbrainz_recent_listens": "changing history or saving a playlist",
        "listenbrainz_top_artists": "recording-level listening history is needed",
        "listenbrainz_recommend_recordings": "resolved recording titles or saved playlists are required",
        "listenbrainz_sitewide_top_artists": "claiming personalized recommendations",
    }
    definitions = [
        {
            "name": name,
            "description": (description + f" Inputs: {', '.join(fields)}. "
                f"Do not use when {avoid[name]}. Ask for missing input or resolve IDs with a search. "
                "Read-only, no external changes; safe to repeat."),
            "parameters": {
                "type": "object",
                "properties": {key: {"type": kind} for key, kind in fields.items()},
                "required": required,
                "additionalProperties": False,
            },
        }
        for name, description, fields, required in _TOOL_SPECS
    ]
    for definition in definitions:
        for key, field in definition["parameters"]["properties"].items():
            if key in {"count", "limit"}:
                field.update(minimum=1, maximum=25)
            elif key == "artist_type":
                field["enum"] = ["top", "similar", "raw"]
    return copy.deepcopy(definitions)


def _count(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 25:
        raise ValueError("count/limit must be an integer from 1 to 25")
    return value


def _nonempty(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value.strip()


def _username(value: str) -> str:
    value = _nonempty(value, "username")
    if any(char in value for char in "/?#"):
        raise ValueError("Invalid ListenBrainz username")
    return value


def _mbid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("mbid must be a valid UUID") from exc


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def _artist_credit(record: dict[str, Any]) -> str:
    return "".join(
        part.get("name", "") + part.get("joinphrase", "")
        if isinstance(part, dict) else str(part)
        for part in record.get("artist-credit", [])
    )


def _recording(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "mbid": raw.get("id"),
        "title": raw.get("title"),
        "artist": _artist_credit(raw),
        "artist_mbids": [part["artist"]["id"] for part in raw.get("artist-credit", [])
                         if isinstance(part, dict) and isinstance(part.get("artist"), dict)
                         and part["artist"].get("id")],
        "length_ms": raw.get("length"),
        "first_release_date": raw.get("first-release-date"),
        "score": raw.get("score"),
        "releases": [
            {"mbid": item.get("id"), "title": item.get("title"), "date": item.get("date")}
            for item in raw.get("releases", [])[:5]
        ],
    }


class BrainzTools:
    """Shared clients, rate limiting, and registered read-only tools."""

    def __init__(self, timeout: float = 20.0):
        self.retry_trace = None
        self.retry_policy = RetryPolicy()
        self.retry_cooldown = RetryCooldown()
        contact = os.getenv("MUSICBRAINZ_CONTACT", "").strip()
        if not contact or contact == "your-real-email@example.com":
            raise ValueError("Set MUSICBRAINZ_CONTACT to your email or project URL in .env")

        headers = {"User-Agent": f"Encore/0.1 ({contact})", "Accept": "application/json"}
        self._mb = httpx.Client(base_url="https://musicbrainz.org/ws/2/", headers=headers, timeout=timeout)
        token = os.getenv("LISTENBRAINZ_TOKEN", "").strip()
        if token:
            headers = {**headers, "Authorization": f"Token {token}"}
        self._lb = httpx.Client(base_url="https://api.listenbrainz.org/1/", headers=headers, timeout=timeout)

    def close(self) -> None:
        self._mb.close()
        self._lb.close()

    def __enter__(self) -> BrainzTools:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    @staticmethod
    def _throttle_musicbrainz() -> None:
        global _MB_NEXT
        with _MB_LOCK:
            time.sleep(max(0.0, _MB_NEXT - time.monotonic()))
            _MB_NEXT = time.monotonic() + 1.1

    def _get(self, service: str, path: str, params: dict[str, Any] | None = None) -> Any:
        client = self._mb if service == "MusicBrainz" else self._lb

        def send():
            if service == "MusicBrainz":
                self._throttle_musicbrainz()
            return client.get(path, params=params)

        def timeout_for(exc):
            phase = next((name for kind, name in (
                (httpx.ConnectTimeout, "connect"), (httpx.WriteTimeout, "write"),
                (httpx.PoolTimeout, "pool")) if isinstance(exc, kind)), "read")
            return client.timeout.as_dict()[phase]

        return read_json(send, provider=service, trace=getattr(self, "retry_trace", None),
                         policy=getattr(self, "retry_policy", None), timeout_seconds=timeout_for,
                         expected_type=dict if service == "MusicBrainz" else (dict, list),
                         cooldown=getattr(self, "retry_cooldown", None))

    # --- MusicBrainz ---
    def musicbrainz_search_artists(self, query: str, limit: int = 5) -> dict[str, Any]:
        query = _nonempty(query, "query")
        result = self._get("MusicBrainz", "artist", {"query": query, "limit": _count(limit), "fmt": "json"})
        return {
            "query": query,
            "total_matches": result.get("count", 0),
            "artists": [
                {"mbid": a.get("id"), "name": a.get("name"), "sort_name": a.get("sort-name"),
                 "type": a.get("type"), "country": a.get("country"),
                 "disambiguation": a.get("disambiguation"), "score": a.get("score")}
                for a in result.get("artists", [])
            ],
        }

    def musicbrainz_search_recordings(self, query: str, limit: int = 5) -> dict[str, Any]:
        query = _nonempty(query, "query")
        result = self._get("MusicBrainz", "recording", {"query": query, "limit": _count(limit), "fmt": "json"})
        return {
            "query": query,
            "total_matches": result.get("count", 0),
            "recordings": [_recording(r) for r in result.get("recordings", [])],
        }

    def musicbrainz_get_artist_recordings(self, artist_mbid: str, limit: int = 5) -> dict[str, Any]:
        """Search an artist's recording credits, not recordings bearing their name.

        MBIDs identify recordings; also collapse normalized titles for a varied
        selection. This is not a ranking and does not expand to related bands.
        """
        artist_mbid = _mbid(artist_mbid)
        limit = _count(limit)
        recordings = []
        seen_ids, seen_titles = set(), set()
        offset = 0
        total = None
        fallback = False
        for page_index in range(3):
            try:
                page = self._get("MusicBrainz", "recording", {
                    "query": f"arid:{artist_mbid}", "limit": 100, "offset": offset, "fmt": "json",
                })
            except ToolFailure as exc:
                # A browse lookup uses the SAME resolved artist MBID. Never turn
                # an artist request into a bare recording-title search, and never
                # bypass rate limits or a Retry-After exceeding the wait budget.
                status = exc.details.get("status_code")
                cooldown = getattr(self, "retry_cooldown", None)
                if (getattr(self, "retry_policy", RetryPolicy()).max_attempts == 1
                        or (cooldown is not None and cooldown.remaining("MusicBrainz") is not None)
                        or page_index != 0 or exc.category != "transient"
                        or getattr(exc, "retry_outcome", None) != "exhausted"
                        or status not in {None, 408, 500, 502, 503, 504}):
                    raise
                fallback = True
                trace = getattr(self, "retry_trace", None)
                if trace is not None:
                    trace.emit("catalog_fallback", strategy="artist_mbid_browse", status="attempted")
                try:
                    page = self._get("MusicBrainz", "recording", {
                        "artist": artist_mbid, "inc": "artist-credits", "limit": 100,
                        "offset": 0, "fmt": "json",
                    })
                except ToolFailure:
                    if trace is not None:
                        trace.emit("catalog_fallback", strategy="artist_mbid_browse", status="error")
                    raise
            rows = page.get("recordings", [])
            total = page.get("recording-count", page.get("count", total))
            if not rows:
                break
            scanned = 0
            for raw in rows:
                scanned += 1
                record = _recording(raw)
                title_key = _normalize(record["title"] or "")
                if (artist_mbid not in record["artist_mbids"] or not record["mbid"]
                        or not title_key or record["mbid"] in seen_ids or title_key in seen_titles):
                    continue
                seen_ids.add(record["mbid"])
                seen_titles.add(title_key)
                recordings.append(record)
                if len(recordings) == limit:
                    break
            offset += scanned
            if fallback or len(recordings) == limit or (total is not None and offset >= total):
                break
        if fallback and getattr(self, "retry_trace", None) is not None:
            self.retry_trace.emit("catalog_fallback", strategy="artist_mbid_browse",
                                  status="ok", returned=len(recordings))
        incomplete = total is not None and offset < total and len(recordings) < limit
        return {
            "artist_mbid": artist_mbid, "requested": limit, "returned": len(recordings),
            "recordings": recordings,
            "match_criteria": "Exact credited artist MBID; distinct recording MBIDs and normalized titles",
            "search_complete": total is not None and offset >= total,
            **({"retrieval": "artist_mbid_browse_fallback"} if fallback else {}),
            "warning": ("Additional search pages remain." if incomplete else
                        "Fewer verified distinct titles found than requested.") if len(recordings) < limit else None,
        }

    def musicbrainz_find_recordings(
        self,
        title: str,
        artist: str,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Find recordings by exact title and credited artist."""

        title = _nonempty(title, "title")
        artist = _nonempty(artist, "artist")
        limit = _count(limit)

        def escape_lucene(value: str) -> str:
            return (
                value.replace("\\", "\\\\")
                     .replace('"', '\\"')
            )

        query = (
            f'recording:"{escape_lucene(title)}" '
            f'AND artistname:"{escape_lucene(artist)}"'
        )

        verified = []
        seen = set()
        artist_ids = set()

        offset = 0
        total = None

        # Check up to 3 pages of 100 search results.
        for _ in range(3):
            page = self._get(
                "MusicBrainz",
                "recording",
                {
                    "query": query,
                    "limit": 100,
                    "offset": offset,
                    "fmt": "json",
                },
            )

            rows = page.get("recordings", [])
            total = page.get("count", total)

            if not rows:
                break

            for raw in rows:
                # Verify exact title independently.
                if _normalize(
                    raw.get("title") or ""
                ) != _normalize(title):
                    continue

                # Verify that the artist is actually
                # credited on this recording.
                matching_credits = []

                for credit in raw.get("artist-credit", []):
                    if not isinstance(credit, dict):
                        continue

                    entity = credit.get("artist") or {}

                    if not isinstance(entity, dict):
                        continue

                    credited_name = credit.get("name") or ""
                    canonical_name = entity.get("name") or ""

                    if (
                        _normalize(credited_name)
                        == _normalize(artist)
                        or _normalize(canonical_name)
                        == _normalize(artist)
                    ):
                        matching_credits.append(credit)

                if not matching_credits:
                    continue

                mbid = raw.get("id")

                if not mbid or mbid in seen:
                    continue

                seen.add(mbid)

                for credit in matching_credits:
                    artist_id = (
                        credit.get("artist") or {}
                    ).get("id")

                    if artist_id:
                        artist_ids.add(artist_id)

                verified.append(_recording(raw))

                if len(verified) >= limit:
                    break

            offset += len(rows)

            if len(verified) >= limit:
                break

            if total is not None and offset >= total:
                break

        # Report whether the search may be incomplete.
        more_pages = (
            total is not None
            and offset < total
            and len(verified) < limit
        )

        if len(artist_ids) > 1:
            warning = (
                "Multiple artist MBIDs share the requested "
                "name. Review artist identities before "
                "treating these results as one performer."
            )
        elif len(verified) >= limit:
            warning = None
        elif more_pages:
            warning = (
                "Found fewer matches than requested. "
                "Additional search pages remain."
            )
        elif not verified:
            warning = (
                "No recordings matched both the exact "
                "title and credited artist."
            )
        else:
            warning = (
                "Fewer matching recordings were found "
                "than requested."
            )

        return {
            "title": title,
            "artist": {
                "name": artist,
                "mbid": (
                    next(iter(artist_ids))
                    if len(artist_ids) == 1
                    else None
                ),
            },
            "match_criteria": {
                "title": "exact",
                "artist": "verified recording artist credit",
            },
            "requested": limit,
            "returned": len(verified),
            "recordings": verified,
            "warning": warning,
        }


    def musicbrainz_lookup_artist(self, mbid: str) -> dict[str, Any]:
        artist = self._get("MusicBrainz", f"artist/{_mbid(mbid)}", {
            "inc": "genres+tags+artist-rels+url-rels", "fmt": "json"})
        return {
            "mbid": artist.get("id"), "name": artist.get("name"),
            "type": artist.get("type"), "country": artist.get("country"),
            "disambiguation": artist.get("disambiguation"), "life_span": artist.get("life-span"),
            "genres": [g.get("name") for g in artist.get("genres", [])],
            "tags": [t.get("name") for t in artist.get("tags", [])[:20]],
            "relations": artist.get("relations", [])[:25],
            "relations_truncated": len(artist.get("relations", [])) > 25,
        }

    def listenbrainz_post(self, path: str, payload: dict[str, Any], params=None) -> Any:
        """Shared authenticated write transport, NOT a model-visible tool.

        One attempt only: retrying a timed-out playlist write may duplicate it.
        """
        if not os.getenv("LISTENBRAINZ_TOKEN", "").strip():
            raise ToolFailure("LISTENBRAINZ_TOKEN is not configured", "fatal")
        try:
            response = self._lb.post(path, json=payload, params=params, timeout=15.0)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise request_failure("ListenBrainz", "write", exc, timeout_seconds=15.0) from None
        try:
            return response.json() if response.content else {}
        except ValueError as exc:
            raise request_failure("ListenBrainz", "write", exc) from None

    def musicbrainz_lookup_recording(self, mbid: str) -> dict[str, Any]:
        raw = self._get("MusicBrainz", f"recording/{_mbid(mbid)}", {"inc": "artists+releases", "fmt": "json"})
        return _recording(raw)

    # --- ListenBrainz ---
    def listenbrainz_recent_listens(self, username: str, count: int = 5) -> dict[str, Any]:
        username = _username(username)
        result = self._get("ListenBrainz", f"user/{username}/listens", {"count": _count(count)})
        listens = []
        for item in (result.get("payload") or {}).get("listens", []):
            metadata = item.get("track_metadata") or {}
            extra = metadata.get("additional_info") or {}
            listens.append({
                "artist": metadata.get("artist_name"), "title": metadata.get("track_name"),
                "release": metadata.get("release_name"), "listened_at": item.get("listened_at"),
                "recording_mbid": extra.get("recording_mbid"),
            })
        return {"username": username, "listens": listens}

    def listenbrainz_top_artists(self, username: str, count: int = 5, time_range: str = "all_time") -> dict[str, Any]:
        username = _username(username)
        result = self._get("ListenBrainz", f"stats/user/{username}/artists", {
            "count": _count(count), "range": time_range,
        })
        payload = result.get("payload") or {}
        return {"username": username, "time_range": time_range, "available": bool(payload), "artists": payload.get("artists", [])}

    def listenbrainz_recommend_recordings(self, username: str, count: int = 5, artist_type: str = "similar") -> dict[str, Any]:
        username = _username(username)
        if artist_type not in {"top", "similar", "raw"}:
            raise ValueError("artist_type must be top, similar, or raw")
        result = self._get("ListenBrainz", f"cf/recommendation/user/{username}/recording", {
            "count": _count(count), "artist_type": artist_type,
        })
        payload = result.get("payload") or {}
        return {"username": username, "artist_type": artist_type, "available": bool(payload), "recordings": payload.get("mbids", [])}

    def listenbrainz_sitewide_top_artists(self, count: int = 5, time_range: str = "all_time") -> dict[str, Any]:
        result = self._get("ListenBrainz", "stats/sitewide/artists", {"count": _count(count), "range": time_range})
        payload = result.get("payload") or {}
        return {"time_range": time_range, "available": bool(payload), "artists": payload.get("artists", [])}

    def validate_listenbrainz_token(self) -> dict[str, Any]:
        if not os.getenv("LISTENBRAINZ_TOKEN", "").strip():
            raise ValueError("LISTENBRAINZ_TOKEN is not configured")
        result = self._get("ListenBrainz", "validate-token")
        return {"valid": result.get("valid"), "user_name": result.get("user_name")}

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch ONLY registered functions, wrapping common tool errors."""
        allowed = {entry[0] for entry in _TOOL_SPECS}
        if name not in allowed:
            return failure(name, ValueError("Unknown tool"))
        if not isinstance(arguments, dict):
            return failure(name, ValueError("Tool arguments must be an object"))
        try:
            return {"ok": True, "tool": name, "data": getattr(self, name)(**arguments)}
        except Exception as exc:
            return failure(name, exc)
