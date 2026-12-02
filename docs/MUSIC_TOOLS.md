# Milestone 2 music tools

The new [music_tools.py](../src/code/music_tools.py) fills missing capabilities.
It uses the existing BrainzTools instance for HTTP and recording verification;
it does not create another HTTP client or duplicate existing registered tools.
Wikipedia adapters are unchanged.

## Reused capabilities

Assignment names map to existing tools rather than new aliases:

| Assignment capability | Existing registered tool |
| --- | --- |
| get_recent_listens | listenbrainz_recent_listens |
| search_recordings | musicbrainz_search_recordings; use musicbrainz_find_recordings for exact title/artist and musicbrainz_get_artist_recordings for artist-only queries |
| lookup_artist | musicbrainz_lookup_artist, now including artist/URL relationships |
| final_answer | Loop-owned control tool, always advertised regardless of router selection |

The registry retains all ten existing Brainz tools and adds fifteen distinct
tools. Runtime Wikipedia discovery and optional cloud consultation are separate.

## New registry entries

| Domain | Names | Source |
| --- | --- | --- |
| listening | get_feedback | ListenBrainz |
| catalog | get_top_recordings_for_artist | ListenBrainz ranking plus existing MusicBrainz recording lookup |
| catalog | verify_recordings | Existing MusicBrainz recording lookup |
| discovery | get_fresh_releases, lb_radio | ListenBrainz |
| library | find_playlists, create_playlist, add_playlist_items, remove_playlist_items, set_feedback, export_playlist, delete_playlist | ListenBrainz |
| memory | search_past_sessions, search_music_knowledge, note_preference | Local SQLite |

Popularity ranking is not a duplicate of the existing unranked artist catalog
selection. Ranked candidates are deduplicated, looked up and checked for the
requested artist MBID in their credits; insufficient verified candidates return
fewer results. Release results identify releases, not verified recordings.
Radio generates an unsaved playlist; verify its recording MBIDs before saving.

The router validates model JSON, supports domain unions and falls back to all
registered domains on failure or uncertainty. The existing `history` extension
is preserved alongside listening/catalog/discovery/library/memory/none. Routing
does not grant write permission.

## Inputs, limits and configuration

Schemas have flat arguments, reject unknown fields and validate types/enums.
Counts and recording batches are limited to 25; days to 90. Each description
documents purpose, exclusions, missing-input recovery and state changes.
Model observations are structurally bounded to approximately 16,000 serialized
characters, with explicit truncation/narrowing guidance instead of broken JSON.

Existing environment names remain unchanged. Remote writes use
`LISTENBRAINZ_TOKEN`; account reads can use `LISTENBRAINZ_USER`. MusicBrainz still
requires `MUSICBRAINZ_CONTACT`. LB Radio also requires a ListenBrainz token.
Export supports Spotify and Apple Music accounts already linked in ListenBrainz;
it does not implement their OAuth setup. Fresh releases are sitewide by default;
an explicit username selects personalized releases. Playlist search filters only
the first 25 metadata entries and says so in its result.

API formats were checked against the official
[ListenBrainz playlist documentation](https://listenbrainz.readthedocs.io/en/latest/users/api/playlist.html),
[popularity documentation](https://listenbrainz.readthedocs.io/en/latest/users/api/popularity.html),
[playlist server implementation](https://github.com/metabrainz/listenbrainz-server/blob/master/listenbrainz/webserver/views/playlist_api.py)
and [discovery implementation](https://github.com/metabrainz/listenbrainz-server/blob/master/listenbrainz/webserver/views/explore_api.py).

## Conservative write boundary

EncoreAgent validates schema arguments before requesting approval. Every write,
including a local preference, requires an approval callback returning exactly
True. Without one it fails closed. The CLI displays the proposed change and asks
the user to type `yes`. Identical rejected writes do not prompt again within the
same turn. These gates are executor policy, not instructions trusted to the LLM.
Direct MusicTools methods are lower-level APIs; application callers must use
the executor if they need its approval boundary.

Create/append require recording IDs observed in MusicBrainz recording results or
explicitly verified in this MusicTools instance. Write tools are not cached and
POST requests have a 15-second timeout with no transport retries.

New playlists are private and prefixed `[Encore]`. A local per-user/title record
reuses successful creations and reserves pending ones before sending a POST.
Uncertain creation outcomes remain blocked for manual reconciliation. This is
not a complete remote duplicate-search or recovery workflow: deleting the local
database loses ownership and retry records. Only locally recorded creations may
be deleted; other deletions raise policy_halt. Append excludes existing IDs;
removal resolves current positions and removes in descending order. Concurrent
external edits and partial multi-request removal failures are not transactional;
inspect remote state before retrying. Export is not idempotent.

These are safety foundations, not completion of every Milestone 4 requirement.

## Minimal local memory foundation

The lazy SQLite store defaults to ignored `memory/encore.sqlite3`. Identity uses
an injected user_id, optional existing `ENCORE_USER_ID`, or `LISTENBRAINZ_USER`;
without an identity, memory operations fail rather than sharing anonymous data.
It stores explicit preferences, indexed text and playlist ownership separately.
Searches are user-scoped lexical substring matches, newest first, with source
references and bounded excerpts. They do not call an LLM or embedding service.

`save_entry(kind, text, source)` is an application ingestion hook, not an LLM
tool. No session summaries or knowledge corpus are automatically generated or
indexed yet. Empty stores honestly return no matches. Saved preferences are not
automatically injected into future prompts yet. `/clear` clears conversation
messages, not the SQLite store. Compression, semantic retrieval, retention and
user-scoped forgetting remain later milestones.

## Verification

Run `uv run python -m pytest -q`. New offline coverage is in
[test_music_tools.py](../tests/unit/test_music_tools.py),
[agent integration tests](../tests/test_agent_smoke.py) and
[router tests](../tests/test_router.py). Tests use synthetic metadata, temporary
databases and mock transports. They cover schema rejection, domain filtering,
reuse/no duplicates, verification, ranking, API payloads, approval, ownership,
idempotency guards, persistent user isolation and context bounds. Existing live
tests remain explicitly opt-in. No live external writes were used to verify
this milestone; live provider/account integration still needs a supervised run.
