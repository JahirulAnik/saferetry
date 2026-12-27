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
    updated_at: float  # when it was started, or when it was done
    arguments: "str | None" = None  # a fingerprint (hash), not the arguments themselves
    reason: "str | None" = None  # why the last repeated call could not find the result


class SQLiteStore:
    """Remember actions in a SQLite file, so they survive a crash or restart.

    Threads and processes on one computer can share the same file.
    """

    def __init__(self, path: "str | os.PathLike[str]", timeout: float = 30.0):
        self.path = os.fspath(path)
        if self.path in ("", ":memory:"):
            raise ValueError("SQLiteStore needs a real file, because it must survive a restart")
        self.path = os.path.abspath(self.path)  # keep this file, also after os.chdir()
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
                " reason TEXT,"
                " PRIMARY KEY (action, key))"
            )
            self._upgrade(db)

    @staticmethod
    def _upgrade(db):
        """Add the columns that files from older versions do not have."""

        def columns():
            return {row[1] for row in db.execute("PRAGMA table_info(actions)")}

        for column in ("arguments", "reason"):  # new in 0.3.0 and in 0.4.0
            if column not in columns():
                try:
                    db.execute(f"ALTER TABLE actions ADD COLUMN {column} TEXT")
                except sqlite3.OperationalError:
                    if column not in columns():  # else another program added it just now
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

    def start(
        self,
        action: str,
        key: str,
        arguments: "str | None" = None,
        started_at: "float | None" = None,
    ) -> bool:
        """Write "started". Return False if this action is already in the notebook."""
        if started_at is None:
            started_at = time.time()
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO actions (action, key, status, updated_at, arguments)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (action, key, STARTED, started_at, arguments),
            )
            return cursor.rowcount == 1

    def get(self, action: str, key: str) -> "Record | None":
        """Return what the notebook says about an action, or None."""
        with self._connect() as db:
            row = db.execute(
                "SELECT status, result, updated_at, arguments, reason FROM actions"
                " WHERE action = ? AND key = ?",
                (action, key),
            ).fetchone()
        if row is None:
            return None
        status, result, updated_at, arguments, reason = row
        value = json.loads(result) if status == DONE else None
        return Record(action, key, status, value, updated_at, arguments, reason)

    def set_reason(self, action: str, key: str, reason: str) -> None:
        """Write why the result is unknown. This does nothing if the action is done."""
        with self._connect() as db:
            # updated_at stays the same, because it says when the action was started.
            db.execute(
                "UPDATE actions SET reason = ? WHERE action = ? AND key = ? AND status = ?",
                (reason, action, key, STARTED),
            )

    def mark_done(self, action: str, key: str, result: Any = None) -> None:
        """Write "done" with the result. The result must work as JSON."""
        text = json.dumps(result)
        with self._connect() as db:
            db.execute(
                "INSERT INTO actions (action, key, status, result, updated_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (action, key) DO UPDATE"
                " SET status = excluded.status, result = excluded.result,"
                " updated_at = excluded.updated_at, reason = NULL",
                (action, key, DONE, text, time.time()),
            )

    def forget(self, action: str, key: str, started_at: "float | None" = None) -> None:
        """Remove an action from the notebook, so that it can run again.

        With ``started_at``, remove it only if it is still the try that started at
        this time. A newer try, or an action that is done, stays in the notebook.
        """
        with self._connect() as db:
            if started_at is None:
                db.execute("DELETE FROM actions WHERE action = ? AND key = ?", (action, key))
            else:
                db.execute(
                    "DELETE FROM actions"
                    " WHERE action = ? AND key = ? AND status = ? AND updated_at = ?",
                    (action, key, STARTED, started_at),
                )

    def unknown(self) -> "list[Record]":
        """List the actions that were started but never finished, oldest first."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT action, key, updated_at, arguments, reason FROM actions"
                " WHERE status = ? ORDER BY updated_at",
                (STARTED,),
            ).fetchall()
        return [Record(action, key, STARTED, None, *rest) for action, key, *rest in rows]
