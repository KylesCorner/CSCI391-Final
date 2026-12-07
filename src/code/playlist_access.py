"""Read actual JSPF playlist contents without conflating listings with detail.

The existing MusicTools instance owns authentication and the provider transport.
No write operation or authority is added here.
"""
from __future__ import annotations

from copy import deepcopy
from difflib import get_close_matches
import re
from uuid import UUID

DETAIL_TOOL = "get_playlist_contents"
DETAIL_SCHEMA = {
    "name": DETAIL_TOOL,
    "description": (
        "Read the current recordings, positions and total track count of an existing ListenBrainz playlist. "
        "Use this, not find_playlists, to answer what is in a playlist, whether it is empty, "
        "or whether a recording is already present. Supply exactly one of playlist_mbid (from an "
        "observed listing or the user) or playlist_title (exact title in the configured account). "
        "If title resolution is ambiguous or misspelled, inspect candidates and clarify if necessary. "
        "Use the returned playlist MBID for subsequent operations. For post-write confirmation, "
        "call this again after the approved write. Read-only. Pagination is local to the fetched detail."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "playlist_mbid": {"type": "string", "minLength": 1, "maxLength": 100},
            "playlist_title": {"type": "string", "minLength": 1, "maxLength": 1000},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        },
        "additionalProperties": False,
    },
}

LISTING_DESCRIPTION = (
    "List existing ListenBrainz playlist metadata (title and identifier), NOT recordings. "
    "Omit username to use the configured ListenBrainz account; authentication is handled by the executor. "
    "Use query only for title substring filtering. Reads only the first 25 metadata entries. "
    "An empty or missing track array in a listing says nothing about the actual playlist. "
    "Use get_playlist_contents to read tracks, check duplicates, determine emptiness or verify a write. Read-only."
)

APPEND_GUIDANCE = (
    " Resolve the playlist via an observed identifier; use get_playlist_contents for current tracks and uniqueness. "
    "If the user asks for any track by a named artist, discover and verify a candidate with MusicBrainz; "
    "do not ask for a UUID the user need not know. If no track or selection criteria are given, ask for a title, artist or permission to choose. "
    "An empty added list means no new recording was appended; do not claim success adding a new track. "
    "After an approved append, use get_playlist_contents for independent readback before claiming it was observed in the playlist."
)


class PlaylistResponseError(RuntimeError):
    """Malformed or incomplete provider response; not evidence of emptiness."""


def _uuid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        raise ValueError("Expected a playlist or recording UUID")
    return str(UUID(value))


def _identifier(value, *, playlist=False):
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    prefix = r"https?://listenbrainz\.org/playlist/" if playlist else r"https?://musicbrainz\.org/recording/"
    for item in values:
        if not isinstance(item, str):
            continue
        match = re.fullmatch(prefix + r"([^/]+)/?", item)
        if match:
            try:
                return _uuid(match.group(1))
            except ValueError:
                continue
    return None


def _text(value, max_length=300):
    return value[:max_length] if isinstance(value, str) and value.strip() else None


def metadata_only(result):
    """Remove list-endpoint placeholder tracks only in the agent-facing result."""
    if not result.get("ok") or not isinstance(result.get("data"), dict):
        return result
    output = deepcopy(result)
    data = output["data"]
    rows = data.get("playlists")
    if not isinstance(rows, list):
        raise PlaylistResponseError("Unexpected playlist listing response")
    for row in rows:
        if not isinstance(row, dict):
            continue
        playlist = row.get("playlist", row)
        if isinstance(playlist, dict):
            playlist.pop("track", None)
            playlist.pop("tracks", None)
            playlist["playlist_mbid"] = _identifier(playlist.get("identifier"), playlist=True)
    data["contents_loaded"] = False
    data["contents_warning"] = "Metadata listing only; use get_playlist_contents for actual recordings."
    return output


def _normalize_title(title):
    return " ".join(re.sub(r"^\s*\[encore\]\s*", "", title, flags=re.I).casefold().split())


def _resolve_title(music, title):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Supply a nonempty playlist title")
    listing = music.find_playlists(limit=25)
    if not isinstance(listing, dict) or not isinstance(listing.get("playlists"), list):
        raise PlaylistResponseError("Unexpected playlist listing response")
    candidates = []
    for row in listing["playlists"]:
        if not isinstance(row, dict):
            continue
        playlist = row.get("playlist", row)
        if not isinstance(playlist, dict):
            continue
        name = playlist.get("title")
        mid = _identifier(playlist.get("identifier"), playlist=True)
        if isinstance(name, str) and mid:
            candidate = {"title": name, "playlist_mbid": mid}
            if candidate not in candidates:
                candidates.append(candidate)
    target = _normalize_title(title)
    exact = [c for c in candidates if _normalize_title(c["title"]) == target]
    if len(exact) == 1:
        return exact[0]["playlist_mbid"], None
    similar = set(get_close_matches(target, [_normalize_title(c["title"]) for c in candidates], n=5, cutoff=0.55))
    return None, {
        "resolution_status": "ambiguous_title" if exact else "title_not_found",
        "contents_loaded": False,
        "candidates": (exact or [c for c in candidates if _normalize_title(c["title"]) in similar])[:5],
        "warning": "No playlist selected. Only the first 25 metadata entries were examined. Confirm the intended title or supply an observed playlist MBID.",
    }


def get_playlist_contents(music, *, playlist_mbid=None, playlist_title=None, offset=0, limit=10):
    """Retrieve the detail endpoint once; distinguish missing tracks from an empty list."""
    if (playlist_mbid is None) == (playlist_title is None):
        raise ValueError("Supply exactly one of playlist_mbid or playlist_title")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("Offset must be nonnegative and limit must be 1–25")
    if playlist_title is not None:
        playlist_mbid, unresolved = _resolve_title(music, playlist_title)
        if unresolved is not None:
            return unresolved
    mid = _uuid(playlist_mbid)
    raw = music._get(f"playlist/{mid}", {"fetch_metadata": "true"})
    if not isinstance(raw, dict) or not isinstance(raw.get("playlist"), dict):
        raise PlaylistResponseError("ListenBrainz detail response missing playlist object")
    playlist = raw["playlist"]
    tracks = playlist.get("track")
    if not isinstance(tracks, list) or any(not isinstance(track, dict) for track in tracks):
        raise PlaylistResponseError("ListenBrainz detail response missing a valid track list; emptiness is unknown")
    # Do not accept a response identifying a different playlist.
    if playlist.get("identifier") is not None and _identifier(playlist["identifier"], playlist=True) != mid:
        raise PlaylistResponseError("ListenBrainz returned a mismatched playlist identifier")
    rows = []
    for pos, track in enumerate(tracks[offset:offset + limit], offset + 1):
        duration = track.get("duration")
        rows.append({"position": pos,
                     "recording_mbid": _identifier(track.get("identifier")),
                     "title": _text(track.get("title")),
                     "artist": _text(track.get("creator")),
                     "duration_ms": duration if type(duration) is int and duration >= 0 else None})
    return {"resolution_status": "resolved", "contents_loaded": True,
            "playlist_mbid": mid, "title": _text(playlist.get("title")),
            "source": f"https://listenbrainz.org/playlist/{mid}",
            "total_tracks": len(tracks), "offset": offset, "returned": len(rows),
            "has_more": offset + len(rows) < len(tracks), "tracks": rows,
            "warning": "Playlist membership is live at retrieval time; missing track metadata is unknown, not invented."}
