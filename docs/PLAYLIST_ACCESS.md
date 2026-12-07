# Playlist detail correction (post-0E)

## Observed failure

A user-playlist listing returns metadata without recordings. The agent treated an empty placeholder `track` array as proof of an empty playlist and repeated the metadata read rather than reading the detail endpoint. The existing provider can retrieve full detail internally for playlist edits, but there was no registered read-only detail capability. The user demonstrated valid credentials, and the error did not require changing working memory or semantic memory.

## Provider contract

Official reference: https://listenbrainz.readthedocs.io/en/latest/users/api/playlist.html

- `GET /1/user/{username}/playlists` lists metadata, not recordings. Existing first-page limit (25) remains unchanged.
- `GET /1/playlist/{playlist_mbid}` returns JSPF playlist detail. `fetch_metadata=true` requests recording metadata.
- An actual `track: []` in a valid detail response can establish an empty returned playlist. Missing or malformed `track` is an error, not an empty playlist.

## Changes

- `playlist_access.py`: `get_playlist_contents` accepts exactly one observed playlist MBID or exact configured-account title. Title matching is case-insensitive, normalizes whitespace and an optional `[Encore]` prefix; duplicate matches and typos return candidates rather than silently selecting. Only the first 25 listing entries are searched. `offset` and `limit` page the fetched detail locally; `total_tracks` describes the returned full track list. Missing track metadata is reported as null. No provider writes are added.
- Agent-facing `find_playlists` results remove placeholder track arrays, add normalized `playlist_mbid`, and explicitly state that contents were not loaded. The existing direct `MusicTools.find_playlists` API stays unchanged.
- `agent.py` registers the new read-only tool using the existing authenticated transport. Fresh playlist metadata and detail reads are excluded from the ReAct result cache so a later read in the same turn can observe changed membership. Standalone live read-only playlist turns are excluded from episodic indexing. Existing episodes are not changed.
- `router.py` adds the detail tool to the library domain and examples for catalog+library compound tasks. No new deterministic intent controller and no runtime modification of the versioned procedural prompt.
- Existing write path and approval gate remain unchanged. Tool descriptions encourage fresh detail verification after an append, distinguish no-op duplicate avoidance from a new addition, and encourage catalog lookup rather than asking for a UUID when a user provides a title/artist. Readback is not yet mandatory; the tool must actually be invoked before a readback claim is warranted. A successful POST alone is not evidence that a subsequent GET observed the recording. Existing append deduplication is MBID-based, not musical-title-based.

## Acceptance

Run `uv run pytest -q tests/test_playlist_access.py`, then `uv run pytest -q`. In an interactive online local-only session, request the playlist list and then the recordings in a specific listed playlist. Check that `get_playlist_contents` is invoked and its response identifies the actual track count. Repeat with a known playlist title or UUID. Test a misspelled title and confirm the model selects the correct observed candidate or asks for clarification, rather than inventing a UUID. After any approved append, ask for a fresh listing of the playlist contents; do not repeat the write if the result is uncertain.

Standalone fixture tests cover the adapter, exact title resolution, ambiguity, typos, pagination, invalid responses, and fresh provider reads. The integration test simulates list-then-detail with an injected model; it needs the full Encore checkout. The actual model's tool-selection behavior, full regression suite, and live provider detail response still require acceptance on the user's machine.

No remote changes, provider writes, prompt revision, database migration, or dependency additions are needed.
