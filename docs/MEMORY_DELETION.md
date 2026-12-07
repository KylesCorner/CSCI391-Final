# Milestone 0F — Local memory administration

## Commands

```bash
uv run python src/code/agent.py --memory
uv run python src/code/agent.py --forget
uv run python src/code/agent.py --memory --json
uv run python src/code/agent.py --interactive
```

In an interactive session:

| Command | Effect |
| --- | --- |
| `/memory` | Inspect the current user's persistent recall record counts. |
| `/clear` | Reset in-process conversation and session evidence/policy. Persistent memory remains. |
| `/forget` | Preview scoped deletion, request confirmation, delete persistent recall records, then reset the active conversation and cached recording verifications. |
| `/exit` | Exit normally. |

The standalone commands run before feature resolution and agent construction: no
Ollama, embedding server, Wikipedia MCP, OpenAI, MusicBrainz or ListenBrainz
calls are required. `--forget` and `--memory` cannot be combined with each other,
a prompt, `--interactive`, `--deep`, or offline mode. Interactive administration
is also unavailable in offline mode, so fixture sessions cannot touch real memory.
`--disable` does not affect the deletion scope. Memory administration is not a
registered model tool; ordinary natural-language requests are not an administrative
command. An explicit `yes` (case-insensitive) is required to commit deletion.
Cancellation, EOF and Ctrl-C at confirmation do not mutate memory or clear the
conversation. Standalone cancellation/error exits with status 1. With `--json`,
counts/status are emitted as JSON and the confirmation notice goes to stderr.

## Identity and scope

The standalone path is the existing repository-relative `memory/encore.sqlite3`.
Identity follows the same precedence as MusicTools: `ENCORE_USER_ID`, otherwise
`LISTENBRAINZ_USER`. It is matched exactly, not case-insensitively or as a wildcard.
Missing identity is an error. Interactive administration uses the active
MusicTools database path and identity. Stop other processes using this identity
before forgetting; no concurrent process or backup is revoked by this command.

| Storage | Action |
| --- | --- |
| `preferences` | Delete the selected user's rows. |
| `entries` | Delete selected user's legacy session and knowledge entries. |
| `episodes_v1` | Delete selected user's trusted and quarantined summaries, goals, vectors, and attached metadata/trace identifiers. |
| `creations` | Preserve local playlist ownership/idempotency ledger, including uncertain creation reservations. |
| In-process history and evidence | Clear after successful interactive deletion, including session policy and cached verification IDs. |
| Other users | Preserve. |
| Shared semantic index, knowledge corpus and procedural prompts | Preserve. |
| Remote account data, playlists, feedback and listening history | Preserve. |

`creations` is user-associated operational data, not a recall store. Preserving it
prevents duplicate playlist creation and retains existing deletion authorization
checks. Both preview and result report its retained row count. This operation
is not an account-data export or an all-personal-data erasure facility.

## Implementation

`memory_admin.py` opens an existing database only (`mode=ro` for inspection,
`mode=rw` for deletion). A missing database is a no-op, not an invitation to
create a database. The table registry is explicit. A missing known table is
allowed for older installations; malformed known tables and unfamiliar tables
or views containing a `user_id` column are rejected rather than silently ignored.
The deletion transaction acquires an immediate write lock, rechecks the preview
counts, rejects unexpected delete-side triggers and inbound foreign keys, executes
parameterized deletes, checks that recall counts are zero and that the ledger
count is unchanged, and commits as a single transaction. On a SQLite error the
transaction is rolled back. The session is reset only after commit. If that
post-commit reset fails, the CLI reports a partial result and exits rather than
continuing with stale context. An audit trace failure cannot undo deletion.

The `memory_forget` trace records counts and `session_cleared`, not deleted text,
preference keys, embeddings, or identity. It is not a deletion of older traces.

## Boundaries and future checkpoint work

SQLite `secure_delete=ON` is requested on the deletion connection as a best-effort
page-content safeguard. Logical deletion does not guarantee physical erasure:
WAL/journal files, disk snapshots, backups, other processes, copied databases,
old midterm storage, terminal/debug logs, prior trace files, remote model logs,
and exported artifacts are not scrubbed. Do not indiscriminately delete a shared
SQLite WAL or journal. Review retained artifacts and your retention policy separately.

The currently inspected master has no checkpoint implementation at the expected
`src/code/checkpoints.py` or `src/code/checkpoint.py` paths. No unscoped checkpoint
file deletion is attempted. The upcoming durable pipeline checkpoint store must
provide a user-scoped deletion contract and join the forget lifecycle; the graded
checkpoint-erasure requirement is still pending. Unknown user-scoped SQLite tables
already fail closed so new stores cannot silently bypass the registry.

## Tests and live acceptance

```bash
uv run pytest -q tests/test_memory_admin.py
uv run pytest -q
```

Use a **dedicated test identity** to avoid deleting real preferences. An example
on a Bash-compatible shell (requires the configured Ollama host to create/retrieve
an episode, but not to forget):

```bash
export ENCORE_USER_ID=encore-0f-smoke
uv run python src/code/agent.py --local-only \
    'I prefer instrumental swing for studying. Remember this for future sessions.'
uv run python src/code/agent.py --memory
uv run python src/code/agent.py --local-only \
    'Use search_past_sessions to recall what I said about studying.'
uv run python src/code/agent.py --forget
# Confirm only if the displayed identity is the intended test identity.
uv run python src/code/agent.py --memory --json
uv run python src/code/agent.py --local-only \
    'Use search_past_sessions to recall what I said about studying.'
unset ENCORE_USER_ID
```

Approve the initial preference write only if the proposed change is appropriate.
Inspect the memory counts and retrieval before deletion; if no episode was stored,
this is not a successful live retrieval/deletion test. After deletion the three
recall counts should be zero, with any creation ledger count unchanged. Inspect
the actual retrieval result after forgetting, not just the final model response.
A new request can create new memories (normal persistence is still enabled), so
check the zero counts immediately after forgetting. Use `--forget` again to clean
up the dedicated test namespace if necessary. The full-checkout regression suite
and live acceptance are required before marking 0F complete.
