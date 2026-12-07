
"""Encore's read-only MusicBrainz and ListenBrainz agent tools."""
from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path
from typing import Any
from uuid import UUID
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from tool_result import ToolFailure, failure, request_failure
from provider_retry import RetryCooldown, RetryPolicy, NoContent, read_json
from listening_history import CANDIDATE_SCHEMA, check_candidates
from discovery import artist_relationships, recommendation_rows

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

_MB_LOCK = threading.Lock()
_MB_NEXT = 0.0

STATISTICS_RANGES = ("this_week", "this_month", "this_year", "week", "month", "quarter", "year", "half_yearly", "all_time")


def _statistics_range(value):
    if value not in STATISTICS_RANGES:
        raise ValueError("time_range must be one of: " + ", ".join(STATISTICS_RANGES))
    return value


def _artist_stats(result, count, time_range):
    if isinstance(result, NoContent):
        return {"time_range": time_range, "available": False, "artists": [],
                "warning": "Statistics have not been calculated by ListenBrainz."}
    payload = _lb_payload(result)
    rows = payload.get("artists")
    if (not isinstance(rows, list) or len(rows) > count or
            ("range" in payload and payload["range"] != time_range) or any(
                not isinstance(row, dict) or not isinstance(row.get("artist_name"), str)
                or not row["artist_name"].strip() or type(row.get("listen_count")) is not int
                or row["listen_count"] < 0 for row in rows)):
        raise ToolFailure("ListenBrainz returned invalid artist statistics", "fatal")
    return {"time_range": time_range, "available": True,
            "artists": [{k: row[k] for k in ("artist_name", "artist_mbid", "listen_count") if k in row} for row in rows],
            **{k: payload[k] for k in ("from_ts", "to_ts", "last_updated", "total_artist_count")
               if type(payload.get(k)) is int}}


# Provider-neutral specifications used by the agent.
_TOOL_SPECS = [
    ("musicbrainz_search_artists", "Search artist names in MusicBrainz.", {"query": "string", "limit": "integer"}, ["query"]),
    ("musicbrainz_search_recordings", "Broad discovery search. A bare query searches recording TITLES, not performers. Do not use this for recordings BY a named artist; resolve the artist MBID and use musicbrainz_get_artist_recordings.", {"query": "string", "limit": "integer"}, ["query"]),
    ("musicbrainz_get_artist_recordings", "Find recordings BY a resolved artist MBID, checking recording artist credits. Use after musicbrainz_search_artists when the user names an artist but no song title. Returns distinct MBIDs and song titles. Explicit associated_bands=true retrieves band-associated tracks, not personal performance evidence; use only when the request permits related band recordings. Do not use for an exact title search or claim these are ranked top tracks.", {"artist_mbid": "string", "limit": "integer", "associated_bands": "boolean"}, ["artist_mbid"]),
    ("musicbrainz_find_recordings", "Find recordings matching an exact title AND a specific artist. Prefer this when both are provided.", {"title": "string", "artist": "string", "limit": "integer"}, ["title", "artist"]),
    ("musicbrainz_lookup_artist", "Look up an artist by MusicBrainz ID (MBID). For a dedicated artist relationship or collaboration request use musicbrainz_get_artist_relationships instead.", {"mbid": "string"}, ["mbid"]),
    ("musicbrainz_get_artist_relationships", "Get direct artist-to-artist relationships by resolved artist MBID. Use for collaboration, band membership, and related artist questions; preserve relationship types and directions, do not infer shared recordings.", {"artist_mbid": "string", "limit": "integer"}, ["artist_mbid"]),
    ("musicbrainz_lookup_recording", "Look up a recording and its releases by MBID.", {"mbid": "string"}, ["mbid"]),
    ("listenbrainz_get_listen_count", "Get the total lifetime number of listens reported by ListenBrainz, not the number of recent rows. Omit username for the configured account.", {"username": "string"}, []),
    ("listenbrainz_get_playing_now", "Read current playback reported by ListenBrainz. Omit username for the configured account. No reported playback does not prove the user is not listening elsewhere.", {"username": "string"}, []),
    ("listenbrainz_recent_listens", "Retrieve up to 25 recent listens, not a lifetime count. Omit username for the configured account.", {"username": "string", "count": "integer"}, []),
    ("listenbrainz_check_recent_recordings", "Check candidate catalog recordings against the entire bounded rolling seven-day scrobble window. Use AFTER verifying candidate recording MBIDs/title/artist; only not_found_in_scrobbles with window_complete=true is exclusion evidence. Do not guarantee actual playback absence. Omit username for own account.", {"username": "string", "candidates": "array"}, ["candidates"]),
    ("listenbrainz_top_artists", "Retrieve a user's top artists. For this month/week/year use this_month/this_week/this_year, not month/week/year (completed periods). Stats are precomputed. Omit username for the configured account.", {"username": "string", "count": "integer", "time_range": "string"}, []),
    ("listenbrainz_recommend_recordings", "Retrieve personalized recording candidate MBIDs in provider rank order. Then call verify_recordings to resolve titles and artists. Omit username for the configured account; omit artist_type unless specifically requested. If recommendations have not been generated, top artists from the same account can ground a separately labeled taste-based fallback; never substitute sitewide popularity.", {"username": "string", "count": "integer", "artist_type": "string"}, []),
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
        "musicbrainz_get_artist_relationships": "the user wants recording identities rather than documented artist relationships",
        "musicbrainz_lookup_recording": "searching without a verified recording MBID",
        "listenbrainz_get_listen_count": "a time-limited count or recording-level history is needed",
        "listenbrainz_get_playing_now": "recent historical listens are requested",
        "listenbrainz_recent_listens": "a total lifetime listen count, current playback, or playlist change is needed",
        "listenbrainz_check_recent_recordings": "candidate recording identities are not established or a different window is requested",
        "listenbrainz_top_artists": "recording-level listening history is needed",
        "listenbrainz_recommend_recordings": "the task is only sitewide popularity or a specific known recording lookup",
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
                field.update(minimum=1, maximum=25, description="Integer from 1 to 25; do not exceed the tool bound.")
            elif key == "username" and definition["name"].startswith("listenbrainz_"):
                field["description"] = "Omit for own configured account; supply an actual username only for an explicitly named account."
            elif key == "time_range":
                field["enum"] = list(STATISTICS_RANGES)
            elif key == "candidates":
                field.update(CANDIDATE_SCHEMA)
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


def _username(value: str | None = None) -> str:
    # Only the reserved variable-name sentinel and omission mean own account.
    # Do not silently replace explicit third-party usernames.
    if value is None or value == "LISTENBRAINZ_USER":
        value = os.getenv("LISTENBRAINZ_USER", "").strip()
        if not value or value == "LISTENBRAINZ_USER":
            raise ValueError("LISTENBRAINZ_USER is not configured; supply an explicit username")
    value = _nonempty(value, "username")
    token = os.getenv("LISTENBRAINZ_TOKEN", "")
    if value in {".", ".."} or any(char in value for char in "/?#%\\") or (token and token in value):
        raise ValueError("Invalid ListenBrainz username")
    return value


def _lb_payload(result: Any) -> dict:
    payload = result.get("payload") if isinstance(result, dict) else None
    if not isinstance(payload, dict):
        raise ToolFailure("ListenBrainz returned an invalid payload", "fatal")
    return payload


def _listen_row(item: Any) -> dict:
    metadata = item.get("track_metadata") if isinstance(item, dict) else None
    if not isinstance(metadata, dict) or any(
        not isinstance(metadata.get(k), str) or not metadata[k].strip()
        for k in ("artist_name", "track_name")
    ):
        raise ToolFailure("ListenBrainz returned invalid track metadata", "fatal")
    extra = metadata.get("additional_info") or {}
    if not isinstance(extra, dict):
        raise ToolFailure("ListenBrainz returned invalid additional metadata", "fatal")
    return {"artist": metadata["artist_name"], "title": metadata["track_name"],
            "release": metadata.get("release_name"), "listened_at": item.get("listened_at"),
            "recording_mbid": extra.get("recording_mbid")}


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


def _endpoint_label(service, path):
    # Only fixed labels enter traces; never include path segments supplied by users.
    parts = path.strip("/").split("/")
    if service == "MusicBrainz":
        return {"artist": "mb_artist", "recording": "mb_recording"}.get(parts[0], "mb_other")
    if len(parts) == 3 and parts[0] == "user":
        return {"listens": "lb_listens", "listen-count": "lb_listen_count", "playing-now": "lb_playing_now", "fresh_releases": "lb_user_fresh_releases"}.get(parts[2], "lb_user_other")
    if parts[:2] == ["stats", "user"] and len(parts) == 4 and parts[3] == "artists":
        return "lb_user_artists"
    if parts == ["stats", "sitewide", "artists"]:
        return "lb_sitewide_artists"
    if parts == ["explore", "fresh-releases"]:
        return "lb_sitewide_fresh_releases"
    if len(parts) == 5 and parts[:3] == ["cf", "recommendation", "user"] and parts[-1] == "recording":
        return "lb_recommendations"
    if parts == ["validate-token"]:
        return "lb_validate_token"
    return "lb_other"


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
                         cooldown=getattr(self, "retry_cooldown", None),
                         endpoint=_endpoint_label(service, path))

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
                 "disambiguation": a.get("disambiguation"), "score": a.get("score"),
                 "life_span": a.get("life-span"),
                 "aliases": [{"name": alias.get("name"), "type": alias.get("type")}
                             for alias in (a.get("aliases") or [])[:10] if isinstance(alias, dict)]}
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

    def musicbrainz_get_artist_recordings(self, artist_mbid: str, limit: int = 5, associated_bands: bool = False) -> dict[str, Any]:
        """Search an artist's recording credits, not recordings bearing their name.

        MBIDs identify recordings; also collapse normalized titles for a varied
        selection. This is not a ranking and does not expand to related bands.
        """
        artist_mbid = _mbid(artist_mbid)
        limit = _count(limit)
        if type(associated_bands) is not bool:
            raise ValueError("associated_bands must be boolean")
        if associated_bands:
            from history_resolution import band_links
            membership = self.musicbrainz_get_artist_relationships(artist_mbid, limit=25)
            links = band_links(membership, artist_mbid)
            recordings = []
            seen = set()
            queried = []
            for group in list(links)[:2]:
                queried.append(group)
                result = self.musicbrainz_get_artist_recordings(group, limit=limit-len(recordings))
                for record in result["recordings"]:
                    if group in record.get("artist_mbids", []) and record["mbid"] not in seen:
                        recordings.append(record)
                        seen.add(record["mbid"])
                        if len(recordings) == limit:
                            break
                if len(recordings) == limit:
                    break
            # Preserve only relevant edges in the result so model-context
            # truncation is less likely to hide the association evidence.
            membership = {"artist_mbid": artist_mbid,
                          "source_url": membership.get("source_url"),
                          "truncated": membership.get("truncated", False),
                          "relationships": [rel for rel in membership["relationships"]
                                            if rel.get("artist_mbid") in queried
                                            and rel.get("relationship_type") == "member of band"
                                            and rel.get("direction") == "forward"]}
            return {"artist_mbid": artist_mbid, "requested": limit, "returned": len(recordings),
                    "recordings": recordings, "band_membership": membership,
                    "queried_band_mbids": queried,
                    "warning": "Band association only; not proof of personal performance. At most two group catalogs examined."}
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

    def musicbrainz_get_artist_relationships(self, artist_mbid: str, limit: int = 10) -> dict[str, Any]:
        artist_mbid, limit = _mbid(artist_mbid), _count(limit)
        raw = self._get("MusicBrainz", f"artist/{artist_mbid}", {"inc": "artist-rels", "fmt": "json"})
        return artist_relationships(raw, artist_mbid, limit)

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
    def listenbrainz_get_listen_count(self, username: str | None = None) -> dict[str, Any]:
        username = _username(username)
        payload = _lb_payload(self._get("ListenBrainz", f"user/{quote(username, safe='')}/listen-count"))
        count = payload.get("count")
        if type(count) is not int or count < 0:
            raise ToolFailure("ListenBrainz returned an invalid listen count", "fatal")
        return {"username": username, "count": count, "source_url":
                f"https://api.listenbrainz.org/1/user/{quote(username, safe='')}/listen-count"}

    def listenbrainz_get_playing_now(self, username: str | None = None) -> dict[str, Any]:
        username = _username(username)
        path = f"user/{quote(username, safe='')}/playing-now"
        payload = _lb_payload(self._get("ListenBrainz", path))
        rows = payload.get("listens")
        flag = payload.get("playing_now")
        if not isinstance(rows, list) or len(rows) > 1 or (flag is not None and type(flag) is not bool):
            raise ToolFailure("ListenBrainz returned invalid playback data", "fatal")
        # Empty list is no reported playback, not proof of silence. Reject
        # contradictory positive flag or unconfirmed nonempty playback.
        if (not rows and flag is True) or (rows and flag is not True):
            raise ToolFailure("ListenBrainz returned inconsistent playback data", "fatal")
        return {"username": username, "playing_now": bool(rows),
                "listen": _listen_row(rows[0]) if rows else None,
                "source_url": f"https://api.listenbrainz.org/1/{path}"}

    def listenbrainz_recent_listens(self, username: str | None = None, count: int = 5) -> dict[str, Any]:
        username = _username(username)
        result = self._get("ListenBrainz", f"user/{quote(username, safe='')}/listens", {"count": _count(count)})
        rows = _lb_payload(result).get("listens")
        if not isinstance(rows, list) or len(rows) > count:
            raise ToolFailure("ListenBrainz returned invalid recent-listen data", "fatal")
        return {"username": username, "listens": [_listen_row(item) for item in rows]}

    def listenbrainz_check_recent_recordings(self, candidates: list[dict], username: str | None = None) -> dict[str, Any]:
        username = _username(username)
        path = f"user/{quote(username, safe='')}/listens"
        return {"username": username, **check_candidates(lambda params: self._get("ListenBrainz", path, params), candidates)}

    def listenbrainz_top_artists(self, username: str | None = None, count: int = 5, time_range: str = "all_time") -> dict[str, Any]:
        username = _username(username)
        result = self._get("ListenBrainz", f"stats/user/{quote(username, safe='')}/artists", {
            "count": _count(count), "range": _statistics_range(time_range),
        })
        return {"username": username, **_artist_stats(result, count, time_range)}

    def listenbrainz_recommend_recordings(self, username: str | None = None, count: int = 5, artist_type: str | None = None) -> dict[str, Any]:
        username, count = _username(username), _count(count)
        if artist_type is not None and artist_type not in {"top", "similar", "raw"}:
            raise ValueError("artist_type must be top, similar, or raw")
        params = {"count": count}
        if artist_type is not None:
            params["artist_type"] = artist_type
        result = self._get("ListenBrainz", f"cf/recommendation/user/{quote(username, safe='')}/recording", params)
        return recommendation_rows(result, username, count, artist_type)

    def listenbrainz_sitewide_top_artists(self, count: int = 5, time_range: str = "all_time") -> dict[str, Any]:
        result = self._get("ListenBrainz", "stats/sitewide/artists", {"count": _count(count), "range": _statistics_range(time_range)})
        return _artist_stats(result, count, time_range)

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
