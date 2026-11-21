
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

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

_MB_LOCK = threading.Lock()
_MB_NEXT = 0.0

# Provider-neutral specifications used by the agent.
_TOOL_SPECS = [
    ("musicbrainz_search_artists", "Search artist names in MusicBrainz.", {"query": "string", "limit": "integer"}, ["query"]),
    ("musicbrainz_search_recordings", "Broad MusicBrainz recording search; use only when title and artist are NOT both specified.", {"query": "string", "limit": "integer"}, ["query"]),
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
    return copy.deepcopy([
        {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {key: {"type": kind} for key, kind in fields.items()},
                "required": required,
                "additionalProperties": False,
            },
        }
        for name, description, fields, required in _TOOL_SPECS
    ])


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

    def _get(self, service: str, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        client = self._mb if service == "MusicBrainz" else self._lb
        for attempt in range(3):
            if service == "MusicBrainz":
                self._throttle_musicbrainz()
            response = client.get(path, params=params)
            if response.status_code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            if response.is_error:
                raise RuntimeError(f"{service} HTTP {response.status_code}: {response.text[:200]}")
            return {} if response.status_code == 204 else response.json()
        raise RuntimeError(f"{service} request failed")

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
        artist = self._get("MusicBrainz", f"artist/{_mbid(mbid)}", {"inc": "genres+tags", "fmt": "json"})
        return {
            "mbid": artist.get("id"), "name": artist.get("name"),
            "type": artist.get("type"), "country": artist.get("country"),
            "disambiguation": artist.get("disambiguation"), "life_span": artist.get("life-span"),
            "genres": [g.get("name") for g in artist.get("genres", [])],
            "tags": [t.get("name") for t in artist.get("tags", [])[:20]],
        }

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
            return {"ok": False, "tool": name, "error": "Unknown tool"}
        if not isinstance(arguments, dict):
            return {"ok": False, "tool": name, "error": "Tool arguments must be an object"}
        try:
            return {"ok": True, "tool": name, "data": getattr(self, name)(**arguments)}
        except (ValueError, TypeError, RuntimeError, httpx.HTTPError) as exc:
            return {"ok": False, "tool": name, "error": str(exc)}
