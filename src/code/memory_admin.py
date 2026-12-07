"""Deterministic, user-scoped local memory administration; no model/provider calls."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "memory" / "encore.sqlite3"
MEMORY_TABLES = ("preferences", "entries", "episodes_v1")
# The creation ledger is a safety/idempotency mechanism, not a recall store.
PRESERVED_TABLES = ("creations",)


class MemoryAdminError(RuntimeError):
    """No deletion committed (or deletion cannot safely proceed)."""


def configured_user(environ):
    return require_user(environ.get("ENCORE_USER_ID") or environ.get("LISTENBRAINZ_USER"))


def require_user(user_id):
    if not isinstance(user_id, str) or not user_id.strip() or "\x00" in user_id:
        raise MemoryAdminError("Configure ENCORE_USER_ID or LISTENBRAINZ_USER before administering memory.")
    # Match the storage layer's exact identity; never normalize across users.
    return user_id


@dataclass(frozen=True)
class MemoryReport:
    preferences: int = 0
    entries: int = 0
    episodes_v1: int = 0
    creations: int = 0

    @property
    def total(self):
        return self.preferences + self.entries + self.episodes_v1

    def as_dict(self):
        return {name: getattr(self, name) for name in (*MEMORY_TABLES, *PRESERVED_TABLES)}


def _connect(path, mode):
    # Neither preview nor deletion may silently create a new database.
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=" + mode,
                           uri=True, timeout=5)


def _schema(db):
    """Reject unfamiliar user-scoped tables instead of silently claiming completeness."""
    tables = {row[0]: row[1] for row in db.execute(
        "SELECT name, type FROM sqlite_schema WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'")}
    known = set(MEMORY_TABLES + PRESERVED_TABLES)
    for name, kind in tables.items():
        # Identifier is from SQLite itself; quote it, never interpolate user data.
        quoted = '"' + name.replace('"', '""') + '"'
        columns = {row[1].casefold() for row in db.execute(f"PRAGMA table_info({quoted})")}
        if name in known and (kind != "table" or "user_id" not in columns):
            raise MemoryAdminError("Unexpected memory schema; no deletion performed.")
        if name not in known and "user_id" in columns:
            raise MemoryAdminError("Unrecognized user-scoped storage; update the deletion registry before forgetting.")
    return set(tables) & known


def _counts(db, user_id, tables):
    return MemoryReport(**{name: db.execute(
        f'SELECT count(*) FROM "{name}" WHERE user_id=? COLLATE BINARY', (user_id,)
    ).fetchone()[0] for name in tables})


def inspect_memory(path, user_id):
    user_id = require_user(user_id)
    path = Path(path)
    if not path.exists():
        return MemoryReport()
    try:
        with closing(_connect(path, "ro")) as db:
            db.execute("BEGIN")
            return _counts(db, user_id, _schema(db))
    except sqlite3.Error as exc:
        raise MemoryAdminError(f"Memory inspection failed ({type(exc).__name__}).") from exc


def forget_memory(path, user_id, *, expected: MemoryReport):
    """Delete all three recall stores in one transaction after an approved preview.

    Counts are checked again under the write lock. Other processes should be stopped
    before forgetting; this does not revoke their ability to write new records later.
    """
    user_id = require_user(user_id)
    path = Path(path)
    if not path.exists():
        if expected != MemoryReport():
            raise MemoryAdminError("Memory changed after preview; repeat the operation.")
        return MemoryReport()
    try:
        with closing(_connect(path, "rw")) as db:
            db.execute("PRAGMA foreign_keys=ON")
            # Best-effort reduction of residual SQLite page contents, not forensic erasure.
            db.execute("PRAGMA secure_delete=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                tables = _schema(db)
                before = _counts(db, user_id, tables)
                if before != expected:
                    raise MemoryAdminError("Memory changed after preview; repeat the operation.")
                # Never allow schema triggers or foreign-key cascades to expand deletion
                # beyond our known tables. Current Encore schema contains neither.
                for table in MEMORY_TABLES:
                    if table not in tables:
                        continue
                    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,)).fetchone():
                        raise MemoryAdminError("Unexpected memory trigger; no deletion performed.")
                for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    quoted = '"' + name.replace('"', '""') + '"'
                    if any(row[2] in MEMORY_TABLES for row in db.execute(f"PRAGMA foreign_key_list({quoted})")):
                        raise MemoryAdminError("Unexpected memory foreign key; no deletion performed.")
                for table in MEMORY_TABLES:
                    if table in tables:
                        db.execute(f'DELETE FROM "{table}" WHERE user_id=? COLLATE BINARY', (user_id,))
                after = _counts(db, user_id, tables)
                if after.total or after.creations != before.creations:
                    raise MemoryAdminError("Deletion verification failed; transaction rolled back.")
            # Context manager committed successfully before we return.
            return before
    except sqlite3.Error as exc:
        raise MemoryAdminError(f"Memory deletion failed ({type(exc).__name__}); no successful deletion reported.") from exc


def run_admin(path, user_id, *, forget=False, confirm=None, output=None, json_output=False,
              clear_session=None, trace=None):
    """CLI adapter. Return True on success, False on cancel/error; do not invoke LLMs."""
    output = sys.stdout if output is None else output
    confirm = input if confirm is None else confirm
    # Keep machine-readable output clean; preview/confirmation messages go to stderr.
    notices = sys.stderr if json_output else output

    def report(status, counts=None, error=None):
        data = {"status": status, "operation": "forget" if forget else "memory"}
        if counts is not None:
            data.update(counts.as_dict(), memory_total=counts.total)
        if error:
            data["error"] = error
        if json_output:
            print(json.dumps(data), file=output)
        elif error:
            print(error, file=output)
        elif status == "cancelled":
            print("Cancelled; no memory or conversation changes made.", file=output)
        elif status == "deleted":
            print(f"Deleted {counts.total} local memory record(s); preserved {counts.creations} playlist safety ledger record(s).", file=output)
        else:
            print(f"Preferences: {counts.preferences}; legacy entries: {counts.entries}; episodes: {counts.episodes_v1}; retained playlist ledger: {counts.creations}.", file=output)

    try:
        preview = inspect_memory(path, user_id)
        if not forget:
            report("inspected", preview)
            return True
        print(f"Forget local memory for configured user {json.dumps(user_id, ensure_ascii=True)}?", file=notices)
        print(f"Delete {preview.preferences} preferences, {preview.entries} legacy entries, "
              f"{preview.episodes_v1} episodes (including embeddings and quarantined episodes).", file=notices)
        print(f"Preserve {preview.creations} playlist safety ledger record(s), other users, shared knowledge and remote data.", file=notices)
        print("Stop other Encore processes first. Logs, backups, old databases and external copies are not erased.", file=notices)
        try:
            if json_output:
                print("Type yes to confirm: ", file=notices, end="", flush=True)
                approved = confirm("")
            else:
                approved = confirm("Type yes to confirm: ")
        except (EOFError, KeyboardInterrupt):
            approved = ""
        if approved.strip().casefold() != "yes":
            report("cancelled")
            return False
        deleted = forget_memory(path, user_id, expected=preview)
    except MemoryAdminError as exc:
        report("error", error=str(exc))
        return False
    # Database commit already happened. Do not imply rollback if post-commit cleanup fails.
    if clear_session is not None:
        try:
            clear_session()
        except Exception:
            report("partial", deleted, "Database deletion committed, but active session reset failed; exit Encore immediately.")
            raise SystemExit(1)
    if trace is not None:
        try:
            trace.emit("memory_forget", deleted_preferences=deleted.preferences,
                       deleted_entries=deleted.entries, deleted_episodes=deleted.episodes_v1,
                       preserved_creations=deleted.creations, session_cleared=clear_session is not None)
        except Exception:
            print("Memory deletion committed; audit trace unavailable.", file=notices)
    report("deleted", deleted)
    return True
