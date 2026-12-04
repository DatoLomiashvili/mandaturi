"""Audit log: append-only, hash chain, tamper detection and its known limit."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from app.audit import GENESIS_HASH, AuditLog, compute_hash
from app.db import Database


@pytest.fixture
def log() -> AuditLog:
    return AuditLog(Database())


def fill(log: AuditLog, n: int = 5) -> None:
    for i in range(n):
        log.append("control", "policy_decision", decision="allow", reason_code="within_mandate",
                   reason_text="გადახდა დაშვებულია", mandate_id="m-001", ref=f"cart:{i}")


def bypass_triggers(log: AuditLog) -> sqlite3.Connection:
    """What an attacker with direct file access could do."""
    conn = log.db.conn
    conn.execute("DROP TRIGGER audit_log_no_update")
    conn.execute("DROP TRIGGER audit_log_no_delete")
    return conn


def test_empty_chain_is_valid(log):
    check = log.verify_chain()
    assert check.ok and check.entries_checked == 0
    assert log.head() == GENESIS_HASH


def test_chain_links(log):
    fill(log, 3)
    entries = list(log.entries())
    assert [e.seq for e in entries] == [1, 2, 3]
    assert entries[0].prev_hash == GENESIS_HASH
    assert entries[1].prev_hash == entries[0].hash
    assert entries[2].prev_hash == entries[1].hash
    assert log.verify_chain().ok
    assert log.head() == entries[-1].hash


def test_georgian_text_round_trips(log):
    e = log.append("control", "x", reason_text="კალათა შეიცვალა")
    assert next(log.entries()).reason_text == "კალათა შეიცვალა"
    assert log.verify_chain().ok and e.seq == 1


def test_update_is_refused(log):
    fill(log, 2)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        log.db.conn.execute("UPDATE audit_log SET decision = 'block' WHERE seq = 1")


def test_delete_is_refused(log):
    fill(log, 2)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        log.db.conn.execute("DELETE FROM audit_log WHERE seq = 1")


def test_edited_row_detected(log):
    fill(log)
    bypass_triggers(log).execute("UPDATE audit_log SET decision = 'block' WHERE seq = 3")
    check = log.verify_chain()
    assert not check.ok and check.first_bad_seq == 3 and "hash" in check.problem


def test_edited_row_with_recomputed_hash_detected_at_next_row(log):
    fill(log)
    conn = bypass_triggers(log)
    row = dict(conn.execute("SELECT * FROM audit_log WHERE seq = 3").fetchone())
    row["decision"] = "block"
    del row["hash"]
    conn.execute("UPDATE audit_log SET decision = 'block', hash = ? WHERE seq = 3", (compute_hash(row),))
    check = log.verify_chain()
    assert not check.ok and check.first_bad_seq == 4 and "prev_hash" in check.problem


def test_deleted_middle_row_detected(log):
    fill(log)
    bypass_triggers(log).execute("DELETE FROM audit_log WHERE seq = 2")
    check = log.verify_chain()
    assert not check.ok and check.first_bad_seq == 3


def test_known_limit_truncation_needs_an_external_head(log):
    """Cutting rows off the END leaves a valid-looking chain. Only a head hash kept
    elsewhere reveals it. This test documents the limit (DECISIONS D14)."""
    fill(log)
    published_head = log.head()
    bypass_triggers(log).execute("DELETE FROM audit_log WHERE seq = 5")
    assert log.verify_chain().ok
    assert log.head() != published_head


def test_concurrent_writers_keep_the_chain(tmp_path):
    path = str(tmp_path / "audit.sqlite3")
    logs = [AuditLog(Database(path)) for _ in range(2)]  # two connections, like two processes

    def worker(log: AuditLog) -> None:
        for _ in range(50):
            log.append("control", "tick")

    threads = [threading.Thread(target=worker, args=(logs[i % 2],)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check = logs[0].verify_chain()
    assert check.ok and check.entries_checked == 200
