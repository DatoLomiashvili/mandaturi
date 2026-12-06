"""The one shared SQLite connection, used from FastAPI's thread pool."""

from __future__ import annotations

import threading

from app.db import Database


def _db(tmp_path) -> Database:
    db = Database(str(tmp_path / "t.db"))
    db.conn.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT NOT NULL);")
    with db.transaction() as c:
        for i in range(200):
            c.execute("INSERT INTO t (v) VALUES (?)", (f"row {i}",))
    return db


def test_reads_from_many_threads_at_once_while_writing_do_not_fail(tmp_path):
    # the bank app asks for eight lists at once after every event; with the bare
    # connection, overlapping reads failed with "bad parameter or other API misuse"
    db = _db(tmp_path)
    errors: list[BaseException] = []

    def read() -> None:
        try:
            for _ in range(50):
                assert len(db.conn.execute("SELECT * FROM t").fetchall()) >= 200
                assert db.conn.execute("SELECT v FROM t WHERE id = ?", (1,)).fetchone()["v"] == "row 0"
        except BaseException as e:  # noqa: BLE001 - collected and asserted below
            errors.append(e)

    def write() -> None:
        try:
            for i in range(50):
                with db.transaction() as c:
                    c.execute("INSERT INTO t (v) VALUES (?)", (f"more {i}",))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=read) for _ in range(8)] + [threading.Thread(target=write)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert db.conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 250


def test_a_read_from_another_thread_waits_for_an_open_transaction(tmp_path):
    db = _db(tmp_path)
    seen: list[int] = []
    inside = threading.Event()

    def read() -> None:
        inside.wait()
        seen.append(db.conn.execute("SELECT COUNT(*) FROM t").fetchone()[0])

    reader = threading.Thread(target=read)
    reader.start()
    with db.transaction() as c:
        c.execute("INSERT INTO t (v) VALUES ('half')")
        inside.set()
        reader.join(timeout=0.2)
        assert reader.is_alive()  # it waits rather than see a half-done write
        c.execute("INSERT INTO t (v) VALUES ('done')")
    reader.join()
    assert seen == [202]


def test_results_behave_like_a_cursor(tmp_path):
    db = _db(tmp_path)
    res = db.conn.execute("SELECT id FROM t ORDER BY id LIMIT 3")
    assert res.fetchone()["id"] == 1
    assert [r["id"] for r in res] == [2, 3]
    assert res.fetchone() is None
    with db.transaction() as c:
        cur = c.execute("INSERT INTO t (v) VALUES ('x')")
        assert cur.lastrowid == 201 and cur.rowcount == 1
