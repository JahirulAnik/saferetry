"""The notebook: a SQLite file that remembers every action."""

import contextlib
import json
import os
import sqlite3
import time
from typing import Any, NamedTuple

STARTED = "started"
DONE = "done"


class Record(NamedTuple):
    """One line in the notebook."""

    action: str
    key: str
    status: str
    result: Any
    updated_at: float
    arguments: "str | None" = None  # a fingerprint (hash), not the arguments themselves


class SQLiteStore:
    """Remember actions in a SQLite file, so they survive a crash or restart.

    Threads and processes on one computer can share the same file.
    """

    def __init__(self, path: "str | os.PathLike[str]", timeout: float = 30.0):
        self.path = os.fspath(path)
        if self.path in ("", ":memory:"):
            raise ValueError("SQLiteStore needs a real file, because it must survive a restart")
        self.timeout = timeout
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS actions ("
                " action TEXT NOT NULL,"
                " key TEXT NOT NULL,"
                " status TEXT NOT NULL,"
                " result TEXT,"
                " updated_at REAL NOT NULL,"
                " arguments TEXT,"
                " PRIMARY KEY (action, key))"
            )
            self._upgrade(db)

    @staticmethod
    def _upgrade(db):
        """Add the column that files from version 0.2.0 and older do not have."""

        def has_arguments():
            return any(row[1] == "arguments" for row in db.execute("PRAGMA table_info(actions)"))

        if not has_arguments():
            try:
                db.execute("ALTER TABLE actions ADD COLUMN arguments TEXT")
            except sqlite3.OperationalError:
                if not has_arguments():  # else another program added it at the same time
                    raise

    @contextlib.contextmanager
    def _connect(self):
        # Every statement commits on its own (isolation_level=None).
        db = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        try:
            # EXTRA makes SQLite wait until "started" is really on the disk. With FULL,
            # the last write can still be lost if the power fails right after it.
            db.execute("PRAGMA synchronous=EXTRA")
            yield db
        finally:
            db.close()

    def start(self, action: str, key: str, arguments: "str | None" = None) -> bool:
        """Write "started". Return False if this action is already in the notebook."""
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO actions (action, key, status, updated_at, arguments)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (action, key, STARTED, time.time(), arguments),
            )
            return cursor.rowcount == 1

    def get(self, action: str, key: str) -> "Record | None":
        """Return what the notebook says about an action, or None."""
        with self._connect() as db:
            row = db.execute(
                "SELECT status, result, updated_at, arguments FROM actions"
                " WHERE action = ? AND key = ?",
                (action, key),
            ).fetchone()
        if row is None:
            return None
        status, result, updated_at, arguments = row
        value = json.loads(result) if status == DONE else None
        return Record(action, key, status, value, updated_at, arguments)

    def mark_done(self, action: str, key: str, result: Any = None) -> None:
        """Write "done" with the result. The result must work as JSON."""
        text = json.dumps(result)
        with self._connect() as db:
            db.execute(
                "INSERT INTO actions (action, key, status, result, updated_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (action, key) DO UPDATE"
                " SET status = excluded.status, result = excluded.result,"
                " updated_at = excluded.updated_at",
                (action, key, DONE, text, time.time()),
            )

    def forget(self, action: str, key: str) -> None:
        """Remove an action from the notebook, so that it can run again."""
        with self._connect() as db:
            db.execute("DELETE FROM actions WHERE action = ? AND key = ?", (action, key))

    def unknown(self) -> "list[Record]":
        """List the actions that were started but never finished, oldest first."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT action, key, updated_at, arguments FROM actions"
                " WHERE status = ? ORDER BY updated_at",
                (STARTED,),
            ).fetchall()
        return [Record(action, key, STARTED, None, at, args) for action, key, at, args in rows]
