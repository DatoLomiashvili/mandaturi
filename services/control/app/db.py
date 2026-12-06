"""One SQLite connection with an explicit, re-entrant write transaction.

Every write goes through `transaction()`, which starts with BEGIN IMMEDIATE so it
takes SQLite's write lock up front. That makes "read the last audit hash, then
insert the next row" atomic, even if a second process opens the same file.
Nested `transaction()` calls join the outer one, so a decision and its audit
entry are committed together or not at all.

FastAPI runs the sync endpoints in a thread pool, and they all share this one
connection. Python's sqlite3 objects are not safe to use from two threads at
once (two overlapping reads fail with "bad parameter or other API misuse"), so
every statement, reads included, takes the same lock as a transaction and reads
its rows before letting go. A read therefore also waits for an open write
transaction and never sees half of one.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


class Result:
    """The rows of one statement, read in full while the lock was held."""

    def __init__(self, cur: sqlite3.Cursor) -> None:
        self.rows: list[Any] = cur.fetchall()
        self.rowcount = cur.rowcount
        self.lastrowid = cur.lastrowid
        self._next = 0

    def fetchone(self) -> Any:
        if self._next >= len(self.rows):
            return None
        self._next += 1
        return self.rows[self._next - 1]

    def fetchall(self) -> list[Any]:
        rest, self._next = self.rows[self._next:], len(self.rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


class LockedConnection:
    """The shared connection, one statement at a time."""

    def __init__(self, raw: sqlite3.Connection, lock: threading.RLock) -> None:
        self.raw = raw
        self._lock = lock

    def execute(self, sql: str, params: Any = ()) -> Result:
        with self._lock:
            return Result(self.raw.execute(sql, params))

    def executescript(self, script: str) -> None:
        with self._lock:
            self.raw.executescript(script)

    def close(self) -> None:
        with self._lock:
            self.raw.close()


class Database:
    def __init__(self, path: str = ":memory:") -> None:
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        if path != ":memory:":
            raw.execute("PRAGMA journal_mode=WAL")
        raw.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        self.conn = LockedConnection(raw, self._lock)
        self._depth = 0

    @contextmanager
    def transaction(self) -> Iterator[LockedConnection]:
        with self._lock:
            if self._depth > 0:
                self._depth += 1
                try:
                    yield self.conn
                finally:
                    self._depth -= 1
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")
            finally:
                self._depth = 0

    def close(self) -> None:
        self.conn.close()
