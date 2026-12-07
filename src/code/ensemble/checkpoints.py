"""Durable, user-scoped read-only pipeline checkpoints for Linux.

A nonblocking flock serializes executors for one database and releases on exit
or process death. SQLite transactions atomically persist each budget charge and
stage completion. No transaction spans a provider/model call.
"""
from __future__ import annotations

import fcntl
import os
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path

from .messages import Request


class BudgetExceeded(Exception):
    pass


class CheckpointError(Exception):
    pass


class Checkpoints:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.parent.stat().st_mode & 0o077:
            raise CheckpointError("checkpoint directory must be private (0700)")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        if self.path.stat().st_mode & 0o077:
            raise CheckpointError("checkpoint database must be private (0600)")
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY, scope TEXT NOT NULL,
                    request TEXT NOT NULL, max_steps INTEGER NOT NULL,
                    steps INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS stages (
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    stage TEXT NOT NULL, message TEXT NOT NULL,
                    degraded INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(run_id, stage)
                );
            """)
            # Backward-compatible migration of 6A/B databases. Serialize schema changes.
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
            for name, spec in (("max_tool_calls", "INTEGER"), ("tool_calls", "INTEGER NOT NULL DEFAULT 0"),
                               ("account_binding", "TEXT")):
                if name not in columns:
                    db.execute(f"ALTER TABLE runs ADD COLUMN {name} {spec}")

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db

    @contextmanager
    def exclusive(self):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CheckpointError("checkpoint executor already active") from exc
            yield
        finally:
            os.close(fd)

    def create(self, scope: str, request: Request, max_steps: int, *, max_tool_calls=None, account_binding=None):
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("a nonempty trusted user scope is required")
        if type(max_steps) is not int or max_steps < 1:
            raise ValueError("max_steps must be a positive integer")
        if max_tool_calls is not None and (type(max_tool_calls) is not int or max_tool_calls < 1):
            raise ValueError("max_tool_calls must be a positive integer")
        with self._db() as db:
            db.execute("INSERT INTO runs(run_id,scope,request,max_steps,max_tool_calls,account_binding) VALUES(?,?,?,?,?,?)",
                       (request.run_id, scope, request.model_dump_json(), max_steps, max_tool_calls, account_binding))

    def load(self, scope, run_id):
        with self._db() as db:
            row = db.execute("SELECT request,max_steps,steps FROM runs WHERE run_id=? AND scope=?",
                             (run_id, scope)).fetchone()
        if row is None:
            raise CheckpointError("run not found in this scope")
        req = Request.model_validate_json(row[0])
        if req.run_id != run_id or not 0 <= row[2] <= row[1] or row[1] < 1:
            raise CheckpointError("invalid saved run")
        return req, row[1], row[2]

    def charge(self, scope, run_id):
        with self._db() as db:
            cur = db.execute("UPDATE runs SET steps=steps+1 WHERE run_id=? AND scope=? AND steps<max_steps",
                             (run_id, scope))
            if cur.rowcount != 1:
                raise BudgetExceeded("shared run-level budget exhausted")

    def run_settings(self, scope, run_id):
        with self._db() as db:
            row = db.execute("SELECT max_tool_calls,tool_calls,account_binding FROM runs WHERE scope=? AND run_id=?", (scope,run_id)).fetchone()
        if row is None:
            raise CheckpointError("run not found in this scope")
        if type(row[1]) is not int or row[1] < 0 or (row[0] is not None and
                (type(row[0]) is not int or row[0] < 1 or row[1] > row[0])):
            raise CheckpointError("invalid saved tool-call budget")
        return row

    def charge_tool(self, scope, run_id):
        with self._db() as db:
            cur = db.execute("UPDATE runs SET tool_calls=tool_calls+1 WHERE scope=? AND run_id=? AND (max_tool_calls IS NULL OR tool_calls<max_tool_calls)", (scope,run_id))
            if cur.rowcount != 1:
                raise BudgetExceeded("shared run-level tool budget exhausted")

    @staticmethod
    def preview_count(path, scope):
        """Read-only preview: do not create/migrate a checkpoint database."""
        path = Path(path)
        if not path.exists():
            return 0
        if path.is_symlink() or path.stat().st_mode & 0o077 or path.parent.stat().st_mode & 0o077:
            raise CheckpointError("checkpoint store must have private permissions")
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=5)) as db:
                return db.execute("SELECT count(*) FROM runs WHERE scope=?", (scope,)).fetchone()[0]
        except sqlite3.Error as exc:
            raise CheckpointError("checkpoint inspection failed") from exc

    def count(self, scope):
        with self._db() as db:
            return db.execute("SELECT count(*) FROM runs WHERE scope=?", (scope,)).fetchone()[0]

    def stages(self, scope, run_id):
        with self._db() as db:
            return {stage: (message, bool(degraded)) for stage, message, degraded in db.execute(
                "SELECT s.stage,s.message,s.degraded FROM stages s JOIN runs r USING(run_id) WHERE s.run_id=? AND r.scope=?",
                (run_id, scope))}

    def save(self, scope, run_id, stage, message, *, degraded=False):
        with self._db() as db:
            cur = db.execute("INSERT INTO stages(run_id,stage,message,degraded) SELECT run_id,?,?,? FROM runs WHERE run_id=? AND scope=?",
                             (stage, message, int(degraded), run_id, scope))
            if cur.rowcount != 1:
                raise CheckpointError("run not found in this scope")

    def forget(self, scope, *, expected_count=None):
        """Logical deletion only; caller must authenticate scope and obtain confirmation."""
        with self.exclusive(), self._db() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT count(*) FROM runs WHERE scope=?", (scope,)).fetchone()[0]
            if expected_count is not None and expected_count != count:
                raise CheckpointError("checkpoint store changed after preview; repeat forget")
            return db.execute("DELETE FROM runs WHERE scope=?", (scope,)).rowcount
